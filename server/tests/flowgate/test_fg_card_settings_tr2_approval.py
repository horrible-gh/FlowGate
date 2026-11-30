"""after review follow approves a TR2 through the TR2 approval itself.

Both follow paths of the card's review stage (no review, and a passed review) approve with
``flowgate.flow.card.settings.runtime.auto_approval.approve``. On the TR2 connected harness of
``tests.e2e.tr2.test_tr2_connected_e2e_0565`` (real DB, real Git worktree, real inbox submission, real TR2 approval:
precheck, source lock, apply, validation, commit) it approves as the unmanned chain does: the issuer's own
permissions, the issuer as the server-owned completion principal (``tr2_principal_required`` no longer
stops it), the document revision and a TR2 attempt key. Without the approve permission nothing is
attempted and the TR2 waits for a person; a refused approval (validation failure, rolled back, retried
once with a new key) leaves it waiting too.

(NR the earlier change, Q #511 o3): the issuer path (no ``authority``) is kept as the
path of a person's work plan result; an AI card's approval passes ``authority="automation"`` — the server's automatic
approval authority — so the same non-admin issuer's TR2 is approved through its own approval, and a refused TR2 is still
retried once and left to a person.

The harness's ``store`` is taken over only to apply the migrations as ``test_fg_card_settings`` applies
them: a statement an earlier migration already made (``idx_chat_cmd_run`` of 136, again in 137) must not
stop the setup. Its token issue is taken over too (``token_scratch_in_storage``): the
harness puts the token scratch outside the storage root, which the token scratch policy refuses. the earlier change the earlier implementation
(T-3): that fixture moved here from ``test_fg_card_approval_tr2_0056``, removed with the card approval.
"""
from __future__ import annotations

import shutil
import sqlite3

import pytest

import tests.e2e.tr2.test_tr2_connected_e2e_0565 as harness
from tests.e2e.tr2.test_tr2_connected_e2e_0565 import (  # noqa: F401 — fixtures used by name
    PROJECT, USER, _Db, _QUERIES, _SCHEMA_DIR, auto_approved_t2, api, env, git, git_head, make_group, repo, submit_tr2,
)

pytestmark = [pytest.mark.skipif(shutil.which("git") is None, reason="git binary unavailable"),
              pytest.mark.usefixtures("card_document_write_gate", "token_scratch_in_storage")]


@pytest.fixture
def card_document_write_gate(monkeypatch):
    """the document write ports the server startup registers
    (``card_document_edit.integration.register``: write gate, author evidence, dedicated writes such as the TR2
    registration, write-released flush), wired here for this test only so the file does not rely on an earlier test
    module having left them in the process-wide port table (alone, ``make_group``'s document creation was refused with
    409 card_document_edit_required and the inbox's TR2 registration with 500). The real handlers, not pass-throughs."""
    from flowgate.flow.card.document_edit.write import author_evidence
    from flowgate.flow.card.document_edit import integration
    from flowgate.flow.card.document_edit.rules import write_gate
    from flowgate.flow.card.document_edit.write.pending import flush
    from flowgate.flow.graph.ports import card_document_ports as ports

    for name, handler in ((ports.DOCUMENT_WRITE_GATE, write_gate.dispatch),
                          (ports.DOCUMENT_AUTHOR_EVIDENCE, author_evidence.current),
                          (ports.DEDICATED_DOCUMENT_WRITE, integration.dedicated),
                          (ports.DOCUMENT_WRITE_RELEASED, flush)):
        monkeypatch.setitem(ports._handlers, name, handler)


def _issue_token(group: dict, scope: str, doc_ref: str) -> str:
    """The harness's token issue without its scratch patch: the token scratch lands where the server puts it."""
    from flowgate.account.identity.tokens import service as token_service

    return token_service.issue(project=PROJECT, group_id=group["group_id"], action_scope=scope, doc_ref=doc_ref,
                               issued_to=USER)["raw_token"]


@pytest.fixture
def token_scratch_in_storage(monkeypatch):
    monkeypatch.setattr(harness, "issue_token", _issue_token)


@pytest.fixture
def store(tmp_path, monkeypatch):
    from flowgate.infra.db import connection as conn_mod
    from flowgate.infra.db import meta_cache

    monkeypatch.setenv("FLOWGATE_STORAGE_DIR", str(tmp_path / "storage"))
    path = str(tmp_path / "card_tr2.db")
    conn = sqlite3.connect(path)
    for sql_file in sorted(_SCHEMA_DIR.glob("*.sql")):
        try:
            conn.executescript(sql_file.read_text(encoding="utf-8"))
        except sqlite3.OperationalError:
            pass
    conn.commit()
    conn.close()

    class _Store(conn_mod.FlowGateStore):
        def __init__(self):
            self._db = _Db(path)
            self._sq = None

        def _sql(self, key):
            return _QUERIES[key]

    previous = conn_mod.STORE
    conn_mod.STORE = _Store()
    meta_cache.clear_all()
    try:
        yield conn_mod.STORE
    finally:
        conn_mod.STORE = previous
        meta_cache.clear_all()

WORKER = "usr_card_worker"           # an issuer without document.approve
BASE = b"greeting = 'hello'\ncount = 1\n"


def _pending_tr2(code):
    group = make_group(code)
    return group, submit_tr2(group, auto_approved_t2(group))


def test_follow_approves_a_tr2_through_its_own_approval_with_the_issuer_authority(env):
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.delivery.report.repository import tr2_approval_attempts as db_attempts

    from flowgate.flow.card.settings.runtime import auto_approval

    repo = env["repo"]
    group, tr2 = _pending_tr2("0201")
    (repo / "gate.ok").write_bytes(b"ok")
    before = git_head(repo)
    assert auto_approval.approve(group["group_id"], tr2, USER) is True
    assert db_docs.get_by_id(tr2)["doc_review_status"] == "approved"
    assert git(repo, "rev-parse", "HEAD^").strip() == before                # the proposal was committed
    assert (repo / "src" / "app.txt").read_bytes() == b"greeting = 'hi'\ncount = 1\n"
    attempts = db_attempts.list_by_doc(tr2)
    assert [(a["state"], a["request_key"].split(":")[0]) for a in attempts] == [("succeeded", "card")]


def test_follow_leaves_a_tr2_to_a_person_when_the_issuer_cannot_approve(env):
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.delivery.report.repository import tr2_approval_attempts as db_attempts
    from flowgate.account.identity.repository import users

    from flowgate.flow.card.settings.runtime import auto_approval

    users.create({"user_id": WORKER, "username": "cardworker", "email": "worker@test.com",
                  "password": "hashed", "is_admin": 0})
    repo = env["repo"]
    group, tr2 = _pending_tr2("0202")
    (repo / "gate.ok").write_bytes(b"ok")
    before = git_head(repo)
    assert auto_approval.approve(group["group_id"], tr2, WORKER) is False
    assert db_docs.get_by_id(tr2)["doc_review_status"] == "pending_review"
    assert db_attempts.list_by_doc(tr2) == [] and git_head(repo) == before
    assert (repo / "src" / "app.txt").read_bytes() == BASE


def test_the_automation_authority_approves_the_tr2_of_an_issuer_without_document_approve(env):
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.delivery.report.repository import tr2_approval_attempts as db_attempts
    from flowgate.account.identity.repository import users

    from flowgate.flow.card.settings.runtime import auto_approval

    users.create({"user_id": WORKER, "username": "cardworker", "email": "worker@test.com",
                  "password": "hashed", "is_admin": 0})
    repo = env["repo"]
    group, tr2 = _pending_tr2("0204")
    (repo / "gate.ok").write_bytes(b"ok")
    before = git_head(repo)
    assert auto_approval.approve(group["group_id"], tr2, WORKER) is False          # the issuer path: unchanged
    assert auto_approval.approve(group["group_id"], tr2, WORKER, auto_approval.AUTOMATION) is True
    assert db_docs.get_by_id(tr2)["doc_review_status"] == "approved"
    assert git(repo, "rev-parse", "HEAD^").strip() == before                        # the proposal was committed
    assert (repo / "src" / "app.txt").read_bytes() == b"greeting = 'hi'\ncount = 1\n"
    attempts = db_attempts.list_by_doc(tr2)
    assert [(a["state"], a["request_key"].split(":")[0]) for a in attempts] == [("succeeded", "card")]


def test_the_automation_authority_with_no_issuer_approves_nothing(env):
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.delivery.report.repository import tr2_approval_attempts as db_attempts

    from flowgate.flow.card.settings.runtime import auto_approval

    repo = env["repo"]
    group, tr2 = _pending_tr2("0205")
    (repo / "gate.ok").write_bytes(b"ok")
    assert auto_approval.approve(group["group_id"], tr2, "", auto_approval.AUTOMATION) is False
    assert db_docs.get_by_id(tr2)["doc_review_status"] == "pending_review" and db_attempts.list_by_doc(tr2) == []


def test_a_refused_tr2_approval_is_rolled_back_and_left_to_a_person(env):
    from flowgate.workspace.document.repository import documents as db_docs
    from flowgate.delivery.report.repository import tr2_approval_attempts as db_attempts

    from flowgate.flow.card.settings.runtime import auto_approval

    repo = env["repo"]
    group, tr2 = _pending_tr2("0203")
    before = git_head(repo)                                                  # gate.ok absent: validation fails
    assert auto_approval.approve(group["group_id"], tr2, USER) is False
    attempts = db_attempts.list_by_doc(tr2)
    assert [(a["state"], a["error_code"]) for a in attempts] == [("failed", "tr2_validation_failed")] * 2
    assert all(a["request_key"].startswith("card:") for a in attempts)
    assert len({a["request_key"] for a in attempts}) == 2                     # retried once, with a new key
    assert db_docs.get_by_id(tr2)["doc_review_status"] == "pending_review"
    assert git_head(repo) == before and (repo / "src" / "app.txt").read_bytes() == BASE
