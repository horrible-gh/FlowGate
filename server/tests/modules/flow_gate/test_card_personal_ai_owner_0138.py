"""flowgate.v02test.0138: a card runs the personal AI its settings name by that AI's OWNER + project RBAC,
whoever started the Flow run.

Several people place cards in one Flow (project RBAC), but a card run's requester (issued_to) is the person
who started the Flow run. Before this change every run gate judged a personal AI by issued_to, so a card with
its author's own AI was refused (provider_unavailable) inside a run someone else had started.

- card runs (graph_exec_id + a card invocation_origin, both server-internal): owner active + project access;
- every other run (chat, Q&A, start dialogs): owner-only, exactly as before (approved (B));
- the fallback chain never carries a personal AI;
- only the owner can put a personal AI on a card (generic AI fields now check it like the role fields).
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from tests.modules.flow_gate.test_personal_ai_selection_0129 import svc, world  # noqa: F401
from tests.modules.flow_gate import test_ai_invoke_no_output_retry_0359 as base
from tests.modules.flow_gate.test_ai_invoke_no_output_retry_0359 import env  # noqa: F401

CARD = {"graph_exec_id": "gx_1", "invocation_origin": {"origin_kind": "card_assigned"}}


def _run(issued_to, **kw):
    return {"project_id": "prj", "issued_to": issued_to, **kw}


class _Rows:
    """users / projects rows for personal_owner_refusal."""

    def __init__(self, users, projects):
        self.users, self.projects = users, projects

    def _fetch_one(self, sql, params=None):
        table = self.users if " FROM users " in sql else self.projects
        return table.get(params[0])


@pytest.fixture
def owners(monkeypatch):
    from flowgate.account.identity.rbac import permission
    from flowgate.infra.db import connection
    rows = _Rows({"member": {"is_active": 1, "is_admin": 0}, "outsider": {"is_active": 1, "is_admin": 0},
                  "admin": {"is_active": 1, "is_admin": 1}, "gone": {"is_active": 0, "is_admin": 0}},
                 {"prj": {"is_active": 1}, "closed": {"is_active": 0}})
    monkeypatch.setattr(connection, "get_store", lambda: rows)
    monkeypatch.setattr(permission, "has_permission",
                        lambda user, project, perm: user == "member" and perm == "project.document.read")
    return rows


def test_card_run_is_recognized_from_server_internal_values_only():
    assert svc.is_card_run("gx", {"origin_kind": "card_assigned"})
    assert svc.is_card_run("gx", {"origin_kind": "card_legacy_attempt"})
    assert svc.is_card_run("gx", {"origin_kind": "card_qa"})
    assert not svc.is_card_run(None, {"origin_kind": "card_assigned"})
    assert not svc.is_card_run("gx", {"origin_kind": "non_card"})
    assert not svc.is_card_run("gx", None)
    assert not svc.run_is_card(None) and not svc.run_is_card({"graph_exec_id": "gx"})


def test_owner_rule_matches_the_agent_job_rule(owners):
    assert svc.personal_owner_refusal("member", "prj") is None
    assert svc.personal_owner_refusal("admin", "prj") is None
    assert svc.personal_owner_refusal("member", None) is None
    assert svc.personal_owner_refusal("outsider", "prj") == "owner_no_project_access"
    assert svc.personal_owner_refusal("gone", "prj") == "owner_inactive"
    assert svc.personal_owner_refusal("nobody", "prj") == "owner_inactive"
    assert svc.personal_owner_refusal("member", "closed") == "project_inactive"
    assert svc.personal_owner_refusal("member", "missing") == "project_inactive"
    assert svc.personal_owner_refusal(None, "prj") == "owner_missing"


def test_owner_rule_fails_closed_when_unreadable(monkeypatch):
    from flowgate.infra.db import connection

    def broken():
        raise RuntimeError("store down")
    monkeypatch.setattr(connection, "get_store", broken)
    assert svc.personal_owner_refusal("member", "prj") == "owner_check_unreadable"


def test_card_refusal_names_the_cause(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(svc, "personal_owner_refusal", lambda owner, project: None)
    assert svc.card_personal_refusal("prj", "alice_remote") is None
    assert svc.card_personal_refusal("prj", "alice_off") == "ai_disabled"
    for pid in ("alice_local", "alice_noagent", "alice_api"):
        assert svc.card_personal_refusal("prj", pid) == "personal_not_runnable"
    for pid in ("sys_a", "missing", None):
        assert svc.card_personal_refusal("prj", pid) == "not_a_personal_ai"
    monkeypatch.setattr(svc, "personal_owner_refusal", lambda owner, project: "owner_no_project_access")
    assert svc.card_personal_refusal("prj", "alice_remote") == "owner_no_project_access"
    assert svc.card_personal_row("prj", "alice_remote") is None
    assert svc.card_personal_provider("prj", "alice_remote") is None


def test_card_run_takes_the_cards_ai_whoever_started_the_run(world, monkeypatch):  # noqa: F811
    seen = []
    monkeypatch.setattr(svc, "personal_owner_refusal", lambda owner, project: seen.append((owner, project)))
    # bob started the Flow run; alice's card names alice's AI -- and the other way round.
    assert svc.run_selectable_provider(_run("bob", **CARD), "alice_remote")["id"] == "alice_remote"
    assert svc.run_selectable_provider(_run("alice", **CARD), "bob_remote")["id"] == "bob_remote"
    assert svc.run_runnable_row(_run("bob", **CARD), "alice_remote")["provider_id"] == "alice_remote"
    # The AI's OWNER is who gets judged, never the run starter.
    assert set(seen) == {("alice", "prj"), ("bob", "prj")}
    # Its own starter and system AI are as before (no owner check needed).
    seen.clear()
    assert svc.run_selectable_provider(_run("alice", **CARD), "alice_remote")["id"] == "alice_remote"
    assert svc.run_selectable_provider(_run("bob", **CARD), "sys_a")["id"] == "sys_a"
    assert seen == []
    # Not runnable stays refused for a card too.
    for pid in ("alice_off", "alice_local", "alice_noagent", "alice_api", "sys_off"):
        assert svc.run_selectable_provider(_run("bob", **CARD), pid) is None


def test_card_run_refuses_an_owner_without_project_access(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(svc, "personal_owner_refusal", lambda owner, project: "owner_no_project_access")
    assert svc.run_selectable_provider(_run("bob", **CARD), "alice_remote") is None
    assert svc.run_runnable_row(_run("bob", **CARD), "alice_remote") is None


def test_every_other_run_keeps_the_owner_only_rule(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(svc, "personal_owner_refusal", lambda owner, project: None)
    for run in (_run("bob"), _run("bob", graph_exec_id="gx_1"),
                _run("bob", invocation_origin={"origin_kind": "card_assigned"}),
                _run("bob", graph_exec_id="gx_1", invocation_origin={"origin_kind": "non_card"})):
        assert svc.run_selectable_provider(run, "alice_remote") is None
        assert svc.run_runnable_row(run, "alice_remote") is None
    assert svc.selectable_provider("prj", "alice_remote", "bob") is None
    # The fallback chain is still system AI only.
    assert [p["id"] for p in svc.resolve_effective("prj")["providers"]] == ["sys_a"]


# ── admission.start_run: the provider tier of a card run ────────────────

class _Resolved(HTTPException):
    """An HTTPException so the start wrapper passes it through untouched."""

    def __init__(self, provider):
        super().__init__(status_code=418, detail={"code": "resolved_for_test"})
        self.provider = provider


def _start_card(monkeypatch, *, provider_id, card=True, refusal=None):
    """start_run up to the end of provider resolution: the capability check that follows it reports the
    provider the run resolved (nothing is leased, issued or started)."""
    from flowgate.ai.providers import provider_capability
    from flowgate.flow.graph.ports import graph_execution_hooks
    # No Graph lifecycle is registered in this harness: the admission hook just runs the start.
    monkeypatch.setattr(graph_execution_hooks, "call",
                        lambda name, *args: args[0]() if name == "admission" else None)
    personal = {"id": "bob_ai", "name": "Bob (AG)", "owner_scope": "user"}
    monkeypatch.setattr(svc, "personal_selectable", lambda user_id: [])
    monkeypatch.setattr(svc, "card_personal_refusal",
                        lambda project_id, pid: (refusal if pid == "bob_ai" else "not_a_personal_ai"))
    monkeypatch.setattr(svc, "card_personal_provider", lambda project_id, pid: dict(personal))

    def report(doc_ref, doc_type, provider):
        raise _Resolved(provider)
    monkeypatch.setattr(provider_capability, "capability_finding", report)
    return base.svc.start_run(
        project_id="flowgate", module="default", group_id=base.GROUP, doc_ref=base.DOC_REF,
        action_scope="new", mode="single", continuation_target_seq=None, continuation_review_mode=False,
        continuation_instruction_mode=None, continuation_locale=None, issued_to="usr_admin",
        api_base_url="http://127.0.0.1:1/flowgate/api/v1", mention_builder=lambda raw, scratch: "## prompt\n",
        provider_id=provider_id,
        graph_exec_id="gx_1" if card else None,
        invocation_origin={"origin_kind": "card_assigned"} if card else None)


def test_start_admits_the_cards_personal_ai_of_another_member(env, monkeypatch):  # noqa: F811
    with pytest.raises(_Resolved) as caught:
        _start_card(monkeypatch, provider_id="bob_ai")
    assert caught.value.provider["id"] == "bob_ai"


def test_start_refuses_it_with_the_owner_reason(env, monkeypatch):  # noqa: F811
    with pytest.raises(HTTPException) as caught:
        _start_card(monkeypatch, provider_id="bob_ai", refusal="owner_no_project_access")
    assert caught.value.status_code == 422
    detail = caught.value.detail
    assert detail["code"] == "provider_unavailable"
    assert (detail["reason"], detail["requested_provider_id"]) == ("owner_no_project_access", "bob_ai")


def test_start_outside_a_card_still_refuses_another_users_ai(env, monkeypatch):  # noqa: F811
    with pytest.raises(HTTPException) as caught:
        _start_card(monkeypatch, provider_id="bob_ai", card=False)
    assert caught.value.status_code == 422 and caught.value.detail["code"] == "provider_unavailable"
    assert "reason" not in caught.value.detail


def test_card_fallback_chain_never_takes_a_personal_ai(env, monkeypatch):  # noqa: F811
    # No AI named: the card run resolves the system chain head, as before.
    with pytest.raises(_Resolved) as caught:
        _start_card(monkeypatch, provider_id=None)
    assert caught.value.provider["id"] == base.P1["id"]


# ── card settings: only the owner puts a personal AI on a card ──────────

def test_generic_card_ai_field_is_owner_only(monkeypatch):
    from flowgate.flow.card.settings.runtime import flow_access
    rows = {"sys": {"owner_scope": "system", "owner_user_id": None},
            "alice_ai": {"owner_scope": "user", "owner_user_id": "alice"}}
    monkeypatch.setattr(flow_access.db_ai_providers, "get_public_row", lambda pid: rows.get(pid))
    assert flow_access.ai_of_another_user("alice_ai", "bob") is True
    assert flow_access.ai_of_another_user("alice_ai", None) is True
    assert flow_access.ai_of_another_user("alice_ai", "alice") is False
    assert flow_access.ai_of_another_user("sys", "bob") is False
    assert flow_access.ai_of_another_user("missing", "bob") is False
