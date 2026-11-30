"""Inbox POST dry-run — the earlier implementation (the earlier change).

Implements the design set the design/the plan/the earlier implementation/. The contract under test:

  * A dry-run (`"dry_run": true`) runs the SAME Step 1~5 validation as a real submit,
    then short-circuits at HTTP 200 with a `would_register` preview — creating no
    document/file/number/DB row/SSE and NOT consuming the token. Its only side effect
    is bumping the per-token `dry_run_count` by exactly 1 (invariant I).
  * Validation *failures* never reach the dry-run branch, so a failed dry-run returns
    the exact same status/message as a real submit and is NOT counted.
  * Per-token limit `FLOWGATE_INBOX_DRYRUN_MAX` (default 5); the (N+1)th attempt is 429
    with no counter bump.
  * Omitting the flag leaves the real path byte-for-byte unchanged (backward compat).

The handler dependencies are monkeypatched, but requests enter through POST /api/v1/inbox so
the tests stay independent of the private handlers being synchronous, async, or threaded.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from inbox_client import post_inbox

os.environ.setdefault("TESTING", "1")

_SERVER_DIR = Path(__file__).resolve().parents[3]
_MIGRATIONS_DIR = _SERVER_DIR / "sql" / "migrations" / "sqlite"


def _body(content: dict) -> dict:
    return json.loads(json.dumps(content))  # defensive copy


@pytest.fixture(autouse=True)
def _edit_port_composition(monkeypatch):
    # requests exercise the same registered edit service as startup.
    from flowgate.flow.graph.ports import card_document_ports
    from flowgate.flow.card.document_edit import integration
    monkeypatch.setattr(card_document_ports, "_handlers", dict(card_document_ports._handlers))
    integration.register()


# ── Common dep patching ────────────────────────────────────────────────────────────────

def _token_rec(scope: str, doc_ref: str, dry_run_count: int = 0) -> dict:
    return {
        "token_id": "tok-1",
        "project": "flowgate",
        # `group_id` is a real tokens column (migration 075a) and Step 3 now
        # compares it as the `group` axis. Leaving it out of the fixture described a token
        # row that cannot exist, and a fail-closed group check is right to refuse it.
        "group_id": "flowgate.default.0050",
        "issued_to": "user-1",
        "action_scope": scope,
        "doc_ref": doc_ref,
        "dry_run_count": dry_run_count,
    }


def _patch_increment(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    inc = MagicMock()
    monkeypatch.setattr(inbox_routes.token_service, "increment_dry_run", inc)
    return inc


# ───────────────────────────── new ─────────────────────────────

def _new_body(**over) -> dict:
    b = {
        "action": "new",
        "project": "flowgate",
        "module": "default",
        "group_name": "flowgate.default.0050",
        "prev_doc_id": "flowgate.default.0050.0001-R",
        "doc_type": "NR",
        "title": "t",
        "content": "body",
    }
    b.update(over)
    return _body(b)


def _patch_new_validation(monkeypatch, token_rec):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    monkeypatch.setattr(inbox_routes, "_normalize_group_name", lambda p, m, g: g)
    monkeypatch.setattr(inbox_routes, "_normalize_doc_id", lambda g, d: d)
    monkeypatch.setattr(inbox_routes.token_service, "verify", lambda _raw: token_rec)
    monkeypatch.setattr(inbox_routes, "has_permission", lambda *a, **k: True)
    monkeypatch.setattr(inbox_routes, "_is_valid_doc_type", lambda *a, **k: True)
    monkeypatch.setattr(inbox_routes.template_provision, "is_design_type", lambda _code: False)
    monkeypatch.setattr(inbox_routes.db_docs, "get_by_id", lambda _id: {"doc_id": _id})
    monkeypatch.setattr(
        inbox_routes, "_resolve_group", lambda *a, **k: {"group_id": "flowgate.default.0050"}
    )


def test_new_dry_run_success(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    _patch_new_validation(monkeypatch, _token_rec("new", "flowgate.default.0050.0001-R"))
    reserve = MagicMock()
    consume = MagicMock()
    monkeypatch.setattr(inbox_routes.numbering_service, "reserve_document", reserve)
    monkeypatch.setattr(inbox_routes.token_service, "consume", consume)
    inc = _patch_increment(monkeypatch)

    resp = post_inbox(_new_body(dry_run=True))
    data = resp.json()

    assert resp.status_code == 200
    assert data["dry_run"] is True and data["ok"] is True
    assert data["would_register"]["action"] == "new"
    assert data["would_register"]["doc_id"] is None        # not numbered yet
    assert data["would_register"]["group_name"] == "flowgate.default.0050"
    assert data["dry_run_count"] == 1 and data["dry_run_remaining"] == 4
    # _handle_new has no body-size check → content_size must NOT appear.
    assert "content_size" not in data["would_register"]["checks_passed"]
    # Side-effect-zero invariant: only the counter moved.
    inc.assert_called_once_with("tok-1")
    reserve.assert_not_called()
    consume.assert_not_called()


def test_new_design_dry_run_rejects_template_mismatch_before_counting(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    _patch_new_validation(monkeypatch, _token_rec("new", "flowgate.default.0050.0001-R"))
    monkeypatch.setattr(inbox_routes.template_provision, "is_design_type", lambda code: code == "P")
    monkeypatch.setattr(
        inbox_routes.template_provision,
        "validate_design_document_structure",
        lambda *_args: {"valid": False, "missing": ["2. Resources"], "out_of_order": []},
    )
    inc = _patch_increment(monkeypatch)
    request = MagicMock()
    request.headers = {}

    resp = post_inbox(
        _new_body(doc_type="P", dry_run=True)
    )
    data = resp.json()
    assert resp.status_code == 422
    assert data["help_url"] == "/help/items/design_template/P"
    inc.assert_not_called()


def test_new_design_dry_run_passes_after_template_structure_match(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    _patch_new_validation(monkeypatch, _token_rec("new", "flowgate.default.0050.0001-R"))
    monkeypatch.setattr(inbox_routes.template_provision, "is_design_type", lambda code: code == "P")
    monkeypatch.setattr(
        inbox_routes.template_provision,
        "validate_design_document_structure",
        lambda *_args: {"valid": True},
    )
    inc = _patch_increment(monkeypatch)
    request = MagicMock()
    request.headers = {}

    resp = post_inbox(
        _new_body(doc_type="P", dry_run=True)
    )
    assert resp.status_code == 200
    inc.assert_called_once_with("tok-1")


def test_new_dry_run_backward_compat_real_path(monkeypatch):
    """No dry_run flag → real path is reached (reserve_document runs), counter untouched."""
    from flowgate.workspace.document.inbox import routes as inbox_routes
    _patch_new_validation(monkeypatch, _token_rec("new", "flowgate.default.0050.0001-R"))
    reserve = MagicMock(side_effect=RuntimeError("boom"))  # blow up just past the branch
    monkeypatch.setattr(inbox_routes.numbering_service, "reserve_document", reserve)
    inc = _patch_increment(monkeypatch)

    resp = post_inbox(_new_body())
    assert resp.status_code == 503   # numbering error → proves we passed the dry-run branch
    reserve.assert_called_once()
    inc.assert_not_called()


def test_new_dry_run_validation_failure_not_counted(monkeypatch):
    """A failing dry-run returns the real path's status and does NOT bump the counter."""
    from flowgate.workspace.document.inbox import routes as inbox_routes
    # Wrong scope → Step 3 fails with 403 before the dry-run branch.
    _patch_new_validation(monkeypatch, _token_rec("edit", "flowgate.default.0050.0001-R"))
    inc = _patch_increment(monkeypatch)

    resp = post_inbox(_new_body(dry_run=True))
    assert resp.status_code == 403
    assert resp.json()["error_message"] == "Context binding mismatch. Use the correct token."
    inc.assert_not_called()


def test_new_dry_run_message_follows_x_locale_header_without_continuation_locale(monkeypatch):
    """a token with no continuation_locale still gets the request's
    X-Locale in the dry-run message, not the ko fallback _maybe_dry_run used before it
    received the caller-resolved locale as an argument."""
    from flowgate.workspace.document.inbox import routes as inbox_routes
    _patch_new_validation(monkeypatch, _token_rec("new", "flowgate.default.0050.0001-R"))
    _patch_increment(monkeypatch)

    resp = post_inbox(_new_body(dry_run=True), headers={"x-locale": "ja"})
    data = resp.json()

    assert resp.status_code == 200
    assert data["message"] == inbox_routes._DRY_RUN_COPY["ja"]["ok"]


def test_new_dry_run_message_follows_x_locale_header_en(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    _patch_new_validation(monkeypatch, _token_rec("new", "flowgate.default.0050.0001-R"))
    _patch_increment(monkeypatch)

    resp = post_inbox(_new_body(dry_run=True), headers={"x-locale": "en"})
    data = resp.json()

    assert resp.status_code == 200
    assert data["message"] == inbox_routes._DRY_RUN_COPY["en"]["ok"]


def test_new_dry_run_continuation_locale_outranks_the_header(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    token_rec = _token_rec("new", "flowgate.default.0050.0001-R")
    token_rec["continuation_locale"] = "ja"
    _patch_new_validation(monkeypatch, token_rec)
    _patch_increment(monkeypatch)

    resp = post_inbox(_new_body(dry_run=True), headers={"x-locale": "en"})
    data = resp.json()

    assert resp.status_code == 200
    assert data["message"] == inbox_routes._DRY_RUN_COPY["ja"]["ok"]


def test_new_dry_run_unsupported_locale_folds_to_ko(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    _patch_new_validation(monkeypatch, _token_rec("new", "flowgate.default.0050.0001-R"))
    _patch_increment(monkeypatch)

    resp = post_inbox(_new_body(dry_run=True), headers={"x-locale": "zh"})
    data = resp.json()

    assert resp.status_code == 200
    assert data["message"] == inbox_routes._DRY_RUN_COPY["ko"]["ok"]


def test_new_dry_run_limit_message_follows_x_locale_header(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    monkeypatch.setenv("FLOWGATE_INBOX_DRYRUN_MAX", "5")
    _patch_new_validation(
        monkeypatch, _token_rec("new", "flowgate.default.0050.0001-R", dry_run_count=5)
    )
    _patch_increment(monkeypatch)

    resp = post_inbox(_new_body(dry_run=True), headers={"x-locale": "ja"})
    data = resp.json()

    assert resp.status_code == 429
    assert data["error_message"] == inbox_routes._DRY_RUN_COPY["ja"]["limit"].format(limit=5)


def test_new_dry_run_limit_exceeded(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    monkeypatch.setenv("FLOWGATE_INBOX_DRYRUN_MAX", "5")
    _patch_new_validation(
        monkeypatch, _token_rec("new", "flowgate.default.0050.0001-R", dry_run_count=5)
    )
    reserve = MagicMock()
    monkeypatch.setattr(inbox_routes.numbering_service, "reserve_document", reserve)
    inc = _patch_increment(monkeypatch)

    resp = post_inbox(_new_body(dry_run=True))
    data = resp.json()
    assert resp.status_code == 429
    assert data["dry_run_count"] == 5 and data["dry_run_remaining"] == 0
    inc.assert_not_called()       # 429 itself is not counted
    reserve.assert_not_called()


# ───────────────────────────── edit ─────────────────────────────

def _edit_body(**over) -> dict:
    b = {
        "action": "edit",
        "project": "flowgate",
        "module": "default",
        "group_name": "flowgate.default.0050",
        "doc_id": "flowgate.default.0050.0003-NR",
        "edit_reason": "rejected",
        "content": "revised",
        "rejection_response": "addressed review feedback",
    }
    b.update(over)
    return _body(b)


def _patch_edit_validation(monkeypatch, token_rec):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    from flowgate.flow.card.document_edit import target
    from flowgate.flow.card.document_edit.legacy import edit as legacy_edit, store as legacy_store
    from flowgate.flow.card.document_edit.agent import rules as agent_rules
    from flowgate.flow.card.document_edit.rules import guards
    from flowgate.flow.card.document_edit.contracts import Body
    from flowgate.flow.graph.store import run_store
    monkeypatch.setattr(run_store, "available", lambda: True)
    monkeypatch.setattr(run_store, "node_run_by_token", lambda token_id: None)
    # These counter/locale unit tests isolate the persistence boundary. The real store,
    # token claim and rejection transaction are covered by test_card_document_edit_agent_0127.
    monkeypatch.setattr(target, "classify_card_slot", lambda doc: target.NON_CARD)
    monkeypatch.setattr(legacy_edit, "has_permission", lambda *a: True)
    monkeypatch.setattr(guards, "check_writable", lambda *a: None)
    monkeypatch.setattr(legacy_store.boundary, "enter", lambda doc, mode, stage: stage(None))
    monkeypatch.setattr(legacy_store, "read_body_bytes", lambda doc: Body("readable", b"old", "old", Path("x.md")))
    monkeypatch.setattr(agent_rules.document_revisions, "get_single_by_doc_revision", lambda *a: None)

    monkeypatch.setattr(inbox_routes, "_normalize_group_name", lambda p, m, g: g)
    monkeypatch.setattr(inbox_routes, "_normalize_doc_id", lambda g, d: d)
    monkeypatch.setattr(inbox_routes.token_service, "verify", lambda _raw: token_rec)
    monkeypatch.setattr(inbox_routes, "has_permission", lambda *a, **k: True)
    monkeypatch.setattr(inbox_routes.db_docs, "get_by_id", lambda _id: {
        "doc_id": _id, "status": "open", "revision_no": 1, "file_path": "x.md",
        "project_id": "flowgate", "module": "default", "type_code": "NR", "owner_id": "user-1",
        # register_binding's group axis resolves the run side straight from
        # this row's group_id (never parsed out of the doc id) -- omitting it here reads
        # as "no group", so it mismatches a token that does carry one.
        "group_id": "flowgate.default.0050",
        "rejection_history": json.dumps([
            {"rejection_id": f"rej-{_id}", "reason": "needs rework"}
        ]),
    })
    monkeypatch.setattr(inbox_routes.document_service, "is_final_approved", lambda _d: False)
    monkeypatch.setattr(inbox_routes.document_service, "is_document_editable", lambda *a, **k: True)
    monkeypatch.setattr(inbox_routes.template_provision, "is_design_type", lambda _code: False)
    monkeypatch.setattr(
        inbox_routes, "_resolve_group", lambda *a, **k: {"group_id": "flowgate.default.0050"}
    )


def test_edit_dry_run_success(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    _patch_edit_validation(monkeypatch, _token_rec("edit", "flowgate.default.0050.0003-NR"))
    consume = MagicMock()
    copy2 = MagicMock()
    monkeypatch.setattr(inbox_routes.token_service, "consume", consume)
    monkeypatch.setattr(inbox_routes.shutil, "copy2", copy2)
    inc = _patch_increment(monkeypatch)

    resp = post_inbox(_edit_body(dry_run=True))
    data = resp.json()

    assert resp.status_code == 200
    assert data["would_register"]["action"] == "edit"
    assert data["would_register"]["doc_id"] == "flowgate.default.0050.0003-NR"  # echoed
    # content supplied → content_size ran; editable always runs.
    assert "content_size" in data["would_register"]["checks_passed"]
    assert "editable" in data["would_register"]["checks_passed"]
    inc.assert_called_once_with("tok-1")
    consume.assert_not_called()
    copy2.assert_not_called()       # no backup/replace side effect


def test_edit_dry_run_message_follows_x_locale_header_without_continuation_locale(monkeypatch):
    """same caller-resolved-locale contract as new, through edit."""
    from flowgate.workspace.document.inbox import routes as inbox_routes
    _patch_edit_validation(monkeypatch, _token_rec("edit", "flowgate.default.0050.0003-NR"))
    monkeypatch.setattr(inbox_routes.token_service, "consume", MagicMock())
    monkeypatch.setattr(inbox_routes.shutil, "copy2", MagicMock())
    _patch_increment(monkeypatch)

    resp = post_inbox(_edit_body(dry_run=True), headers={"x-locale": "ja"})
    data = resp.json()

    assert resp.status_code == 200
    assert data["message"] == inbox_routes._DRY_RUN_COPY["ja"]["ok"]


def test_edit_dry_run_continuation_locale_outranks_the_header(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    token_rec = _token_rec("edit", "flowgate.default.0050.0003-NR")
    token_rec["continuation_locale"] = "en"
    _patch_edit_validation(monkeypatch, token_rec)
    monkeypatch.setattr(inbox_routes.token_service, "consume", MagicMock())
    monkeypatch.setattr(inbox_routes.shutil, "copy2", MagicMock())
    _patch_increment(monkeypatch)

    resp = post_inbox(_edit_body(dry_run=True), headers={"x-locale": "ja"})
    data = resp.json()

    assert resp.status_code == 200
    assert data["message"] == inbox_routes._DRY_RUN_COPY["en"]["ok"]


# ───────────────────────────── review ─────────────────────────────

def _review_body(**over) -> dict:
    b = {
        "action": "review",
        "project": "flowgate",
        "doc_id": "flowgate.default.0050.0005-D",
        "verdict": "pass",
        "findings": [],
        "comment": "ok",
    }
    b.update(over)
    return _body(b)


def test_review_dry_run_success(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    from flowgate.workspace.document.repository import document_reviews as db_reviews
    monkeypatch.setattr(
        inbox_routes.token_service, "verify",
        lambda _raw: _token_rec("review", "flowgate.default.0050.0005-D"),
    )
    monkeypatch.setattr(inbox_routes, "has_permission", lambda *a, **k: True)
    monkeypatch.setattr(inbox_routes.db_docs, "get_by_id", lambda _id: {
        "doc_id": _id, "group_id": "flowgate.default.0050", "revision_no": 0, "title": "t",
    })
    insert = MagicMock()
    consume = MagicMock()
    monkeypatch.setattr(db_reviews, "insert_review", insert)
    monkeypatch.setattr(inbox_routes.token_service, "consume", consume)
    inc = _patch_increment(monkeypatch)
    from flowgate.delivery.report.review import review_receipt as review_receipt_service
    monkeypatch.setattr(review_receipt_service, "issue", lambda **_k: (
        inc("tok-1") or {
            "receipt": "receipt-r0001", "payload_identity": "a" * 64,
            "expires_at": "2030-01-01T00:00:00+09:00",
        }
    ))

    resp = post_inbox(
        _review_body(dry_run=True, findings=[{"locus": "a", "note": "b"}])
    )
    data = resp.json()

    assert resp.status_code == 200
    assert data["would_register"]["action"] == "review"
    assert data["would_register"]["verdict"] == "pass"
    assert data["would_register"]["finding_count"] == 1
    inc.assert_called_once_with("tok-1")
    insert.assert_not_called()
    consume.assert_not_called()


# ───────────────────────────── helpers ─────────────────────────────

def test_truthy_normalization():
    from flowgate.workspace.document.inbox.routes import _truthy
    assert _truthy(True) is True
    assert _truthy(1) is True
    assert _truthy("true") is True and _truthy("YES") is True and _truthy("1") is True
    # The trap bool() falls into: a non-empty "false" string must be False.
    assert _truthy("false") is False
    assert _truthy(False) is False and _truthy(0) is False
    assert _truthy(None) is False and _truthy("") is False


def test_dryrun_max_env(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    monkeypatch.delenv("FLOWGATE_INBOX_DRYRUN_MAX", raising=False)
    assert inbox_routes._dryrun_max() == 5
    monkeypatch.setenv("FLOWGATE_INBOX_DRYRUN_MAX", "12")
    assert inbox_routes._dryrun_max() == 12
    monkeypatch.setenv("FLOWGATE_INBOX_DRYRUN_MAX", "not-an-int")
    assert inbox_routes._dryrun_max() == 5     # falls back to default


# ───────────────────────────── DB layer (migration 043 + CRUD) ─────────────────────────────

def test_migration_043_adds_dry_run_count(all_migrations_db):
    """tokens.dry_run_count exists as INTEGER NOT NULL DEFAULT 0, and backfills to 0."""
    conn = all_migrations_db
    cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(tokens)").fetchall()}
    assert "dry_run_count" in cols
    col = cols["dry_run_count"]
    assert col["type"].upper() == "INTEGER"
    assert col["notnull"] == 1
    assert str(col["dflt_value"]) == "0"

    # A row inserted without the column gets 0 by default (DB0008 §2.3 backfill).
    conn.execute(
        "INSERT INTO tokens (token_id, hash, pepper_id, project, group_id, doc_ref, "
        " action_scope, issued_to, created_at, expires_at) "
        "VALUES ('tok_dr', 'h_dr', 'p1', '__SYSTEM__', NULL, 'd', 'new', 'usr_admin', "
        " datetime('now'), datetime('now','+8 hours'))",
    )
    row = conn.execute(
        "SELECT dry_run_count FROM tokens WHERE token_id='tok_dr'"
    ).fetchone()
    assert row["dry_run_count"] == 0
    # The increment SQL (mirrors db_tokens.increment_dry_run) bumps by exactly 1.
    conn.execute("UPDATE tokens SET dry_run_count = dry_run_count + 1 WHERE token_id='tok_dr'")
    row = conn.execute("SELECT dry_run_count FROM tokens WHERE token_id='tok_dr'").fetchone()
    assert row["dry_run_count"] == 1
    conn.execute("DELETE FROM tokens WHERE token_id='tok_dr'")
    conn.commit()


def test_db_increment_dry_run_issues_atomic_update(monkeypatch):
    """db_tokens.increment_dry_run runs a single atomic +1 UPDATE keyed by token_id."""
    from flowgate.account.identity.repository import tokens as db_tokens

    calls = []

    class _FakeStore:
        def _execute(self, sql, params):
            calls.append((sql, params))

    monkeypatch.setattr(db_tokens, "get_store", lambda: _FakeStore())
    db_tokens.increment_dry_run("tok-xyz")

    assert len(calls) == 1
    sql, params = calls[0]
    assert "dry_run_count = dry_run_count + 1" in sql
    assert "WHERE token_id = ?" in sql
    assert params == ["tok-xyz"]


def test_token_service_increment_delegates(monkeypatch):
    """token_service.increment_dry_run delegates to db_tokens (dependency boundary)."""
    from flowgate.account.identity.tokens import service as token_service
    spy = MagicMock()
    monkeypatch.setattr(token_service.db_tokens, "increment_dry_run", spy)
    token_service.increment_dry_run("tok-abc")
    spy.assert_called_once_with("tok-abc")


# #47-2: TR commit messages must be validated before registration/dry-run.
@pytest.fixture
def tr_message_submission(monkeypatch):
    from flowgate.workspace.document.inbox import routes as inbox_routes
    _patch_new_validation(monkeypatch, _token_rec("new", "flowgate.default.0050.0001-R"))
    from flowgate.flow.graph.ports import graph_source_hooks
    monkeypatch.setattr(graph_source_hooks, "require_writable", lambda *a, **k: None)
    from flowgate.flow.graph.engine.run import result_slot_binding
    from flowgate.workspace.project.repository import module_identifiers
    monkeypatch.setattr(result_slot_binding, "reject_legacy_new", lambda *a: None)
    monkeypatch.setattr(inbox_routes, "_disposed_group_fail", lambda *a: None)
    monkeypatch.setattr(module_identifiers, "canonical_group_module", lambda p, g, m: m)
    monkeypatch.setattr(inbox_routes.git_service, "worktree_untracked_summary", lambda *a: None)
    monkeypatch.setattr(inbox_routes, "_find_body_twin", lambda *a, **k: None)
    monkeypatch.setattr(inbox_routes.tr_scope_service, "evaluate", lambda **k: None)
    monkeypatch.setattr(inbox_routes, "_prior_tr_declared", lambda *a: [])
    monkeypatch.setattr(inbox_routes.tr_scope_service, "resolve_attempt_scope", lambda *a: None)
    reserve = MagicMock()
    consume = MagicMock()
    create = MagicMock()
    monkeypatch.setattr(inbox_routes.numbering_service, "reserve_document", reserve)
    monkeypatch.setattr(inbox_routes.token_service, "consume", consume)
    monkeypatch.setattr(inbox_routes.db_docs, "create", create)
    return reserve, consume, create, _patch_increment(monkeypatch)


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("message", [None, "", "   \t", "한글", "fix: café", "\u00a0fix: text", "fix: a\nbody", "fix: a\rbody", "fix: a\r\nbody", "x" * 201])
def test_tr_invalid_commit_message_has_no_registration_side_effects(tr_message_submission, message, dry_run):
    body = _new_body(doc_type="TR", dry_run=dry_run)
    if message is not None:
        body["commit_message"] = message
    response = post_inbox(body)
    assert response.status_code == 422
    data = response.json()
    assert data["error"]["code"] == "invalid_commit_message"
    assert "type(scope): summary" in data["error_message"]
    assert "fix(git):" in data["error_message"]
    for side_effect in tr_message_submission:
        side_effect.assert_not_called()


@pytest.mark.parametrize("message", ["fix(git): validate TR commit messages", "plain English summary", "x" * 200, "  fix: normalize   spaces  "])
def test_tr_ascii_commit_message_accepts_any_format(tr_message_submission, message):
    response = post_inbox(_new_body(doc_type="TR", dry_run=True, commit_message=message))
    assert response.status_code == 200, response.text
    assert response.json()["would_register"]["doc_type"] == "TR"
    for side_effect in tr_message_submission[:3]:
        side_effect.assert_not_called()
    tr_message_submission[3].assert_called_once_with("tok-1")


@pytest.mark.parametrize("doc_type", ["NR", "TSR"])
@pytest.mark.parametrize("message", [None, "", "한글\n메시지", "x" * 201])
def test_non_tr_commit_message_remains_ignored(tr_message_submission, doc_type, message):
    response = post_inbox(_new_body(doc_type=doc_type, dry_run=True, commit_message=message))
    # TSR is server-assembled and already rejects manual new submissions.
    assert response.status_code == (409 if doc_type == "TSR" else 200), response.text
    if doc_type == "TSR":
        tr_message_submission[3].assert_not_called()
    else:
        tr_message_submission[3].assert_called_once_with("tok-1")
