"""flowgate.v02test.F138 TC4 / TC7: a refused card AI tells its real reason, and another user's personal AI on a card
is shown with its owner instead of "(없는 AI)".

TC4 — the admission's refusal ``reason`` (``owner_no_project_access``, ``owner_inactive``, ``ai_disabled``,
``personal_not_runnable`` ...) and the refused AI id used to be dropped by ``node_dispatch._start_failure_info``, so the
card only said "AI 사용 불가 / 이 프로젝트에서 켜져 있지 않은 AI". Now they ride the kept safe detail to the node wire
(``dispatch.start_failure``) and the command result (``failure.cause`` with the AI's and its owner's names), and the
stored-AI / final-fence refusals of a card run name the owner's cause too.

TC7 — ``ai_roles`` marks a role holding another user's personal AI with ``owner_display_name`` (never widening the
options list).

The end-to-end case runs on the harness of ``test_fg_ai_roles_l2_assignment`` (real SQLite DB with every migration, the
real Graph routes, the stage assignment feature on), as ``test_graph_start_conflict_detail_0140`` does. No AI, server or
shared DB is used.
"""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from test_fg_ai_roles_l2_assignment import (  # noqa: F401 — fixtures used by name
    FA, X, Y, _h, _sql, db_path, decided, env, events, flow, node_run, one, roles, start, wired,
)

REFUSED = {"code": "provider_unavailable", "message": "The selected AI provider is not enabled for this project.",
           "reason": "owner_no_project_access", "requested_provider_id": Y}


@pytest.fixture(autouse=True)
def card_document_write_gate(monkeypatch):
    """The write gate the server startup registers, as ``test_graph_start_conflict_detail_0140`` wires it."""
    from flowgate.flow.card.document_edit.rules import write_gate
    from flowgate.flow.graph.ports import card_document_ports as ports

    monkeypatch.setitem(ports._handlers, ports.DOCUMENT_WRITE_GATE, write_gate.dispatch)
    yield


# ── TC4 units ────────────────────────────────────────────────────────────────

def test_the_kept_detail_keeps_the_refused_card_ai_reason_and_id_as_short_codes_only():
    from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch
    from flowgate.flow.graph.engine.run import apply as run_apply

    info = node_dispatch._start_failure_info(HTTPException(422, detail=REFUSED))
    assert info == REFUSED
    unsafe = node_dispatch._start_failure_info(HTTPException(422, detail={
        **REFUSED, "reason": "owner no access /etc/passwd", "requested_provider_id": "../../aip"}))
    assert "reason" not in unsafe and "requested_provider_id" not in unsafe and unsafe["code"] == "provider_unavailable"
    # the node wire reads the two keys back (start_failure_of filters by _START_FAILURE_FIELDS)
    assert {"reason", "requested_provider_id"} <= set(run_apply._START_FAILURE_FIELDS)


def test_the_stage_failed_detail_adds_the_reason_once():
    from flowgate.flow.graph.run import command_result as cr

    data = {"fail_cause": "start_refused:provider_unavailable", "fail_detail": dict(REFUSED)}
    assert cr._stage_failed_detail(data, {}) == "start_refused:provider_unavailable: owner_no_project_access"
    old = {"fail_cause": "start_refused:provider_unavailable", "fail_detail": {"code": "provider_unavailable"}}
    assert cr._stage_failed_detail(old, {}) == "start_refused:provider_unavailable"          # before F138: unchanged
    assert cr._start_refusal_cause(old) is None


def test_the_refusal_cause_names_the_ai_and_its_owner(monkeypatch):
    from flowgate.account.identity.repository import users
    from flowgate.ai.providers.repository import ai_providers
    from flowgate.flow.graph.run import command_result as cr

    rows = {"aip_own": {"provider_id": "aip_own", "name": "F138 Owner Claude (AG)", "owner_scope": "user",
                        "owner_user_id": "u_owner"},
            "aip_sys": {"provider_id": "aip_sys", "name": "Claude Opus 5.5", "owner_scope": "system",
                        "owner_user_id": None}}
    monkeypatch.setattr(ai_providers, "get_public_row", rows.get)
    monkeypatch.setattr(users, "usernames_by_ids", lambda ids: {"u_owner": "f138_owner"})
    data = {"fail_cause": "start_refused:provider_unavailable", "provider_id": "aip_own", "provider_name": "old name",
            "fail_detail": {**REFUSED, "requested_provider_id": "aip_own"}}
    assert cr._start_refusal_cause(data) == {"reason": "owner_no_project_access", "provider_id": "aip_own",
                                             "provider_name": "F138 Owner Claude (AG)", "owner_name": "f138_owner"}
    system = {**data, "fail_detail": {**REFUSED, "requested_provider_id": "aip_sys"}}
    assert cr._start_refusal_cause(system)["owner_name"] is None
    # a failed lookup still tells the reason (the assignment's own name kept when it is the same AI)
    monkeypatch.setattr(ai_providers, "get_public_row", lambda pid: (_ for _ in ()).throw(RuntimeError("db")))
    assert cr._start_refusal_cause(data) == {"reason": "owner_no_project_access", "provider_id": "aip_own",
                                             "provider_name": "old name", "owner_name": None}


def test_a_card_runs_stored_ai_refusal_names_the_owner_cause(monkeypatch):
    from flowgate.ai.invoke.engine import admission as adm

    monkeypatch.setattr(adm.role_invocations, "refused", lambda *a, **kw: None)
    with pytest.raises(HTTPException) as caught:
        adm._refuse_unavailable_stored_provider("aip_own", "doc", 2, {"origin_kind": "card_assigned"}, "gx",
                                                card_reason="owner_inactive")
    assert (caught.value.detail["reason"], caught.value.detail["requested_provider_id"]) == ("owner_inactive", "aip_own")
    with pytest.raises(HTTPException) as caught:
        adm._refuse_unavailable_stored_provider("aip_own", "doc", 2, {"origin_kind": "non_card"}, None)
    assert caught.value.detail["reason"] == "stored_provider_not_selectable"                    # unchanged


def test_the_final_fence_tells_a_card_runs_owner_cause_only(monkeypatch):
    from flowgate.ai.invoke.engine import admission as adm

    causes = {"aip_own": "ai_disabled", "aip_sys": "not_a_personal_ai"}
    monkeypatch.setattr(adm.ai_settings_service, "card_personal_refusal", lambda project, pid: causes[pid])
    card = {"project_id": "prj", "graph_exec_id": "gx", "invocation_origin": {"origin_kind": "card_assigned"}}
    assert adm._card_register_refusal(card, "aip_own") == "ai_disabled"
    assert adm._card_register_refusal(card, "aip_sys") is None                  # a system row: no owner cause
    assert adm._card_register_refusal({"project_id": "prj"}, "aip_own") is None  # not a card run
    monkeypatch.setattr(adm.ai_settings_service, "card_personal_refusal",
                        lambda project, pid: (_ for _ in ()).throw(RuntimeError("db")))
    assert adm._card_register_refusal(card, "aip_own") == "owner_check_unreadable"


# ── TC7 unit ─────────────────────────────────────────────────────────────────

def test_ai_roles_marks_another_users_personal_ai_with_its_owner(monkeypatch):
    from flowgate.account.identity.repository import users
    from flowgate.ai.roles import card_roles

    rows = {"aip_own": {"owner_scope": "user", "owner_user_id": "u_owner"},
            "aip_mine": {"owner_scope": "user", "owner_user_id": "u_admin"},
            "aip_sys": {"owner_scope": "system", "owner_user_id": None}}
    monkeypatch.setattr(card_roles.availability, "lookup", rows.get)
    monkeypatch.setattr(card_roles, "isolated_read", lambda read, savepoint: read())
    monkeypatch.setattr(users, "usernames_by_ids", lambda ids: {"u_owner": "f138_owner", "u_admin": "test"})

    shown = {"execution": {"provider_id": "aip_own"}, "review": {"provider_id": "aip_sys"},
             "instruction": {"provider_id": "aip_mine"}}
    card_roles._mark_foreign_personal(shown, "u_admin")
    assert shown["execution"]["owner_display_name"] == "f138_owner"
    assert "owner_display_name" not in shown["review"] and "owner_display_name" not in shown["instruction"]
    own = {"execution": {"provider_id": "aip_own"}}
    card_roles._mark_foreign_personal(own, "u_owner")                           # the owner sees their own AI
    assert "owner_display_name" not in own["execution"]
    gone = {"execution": {"provider_id": "aip_deleted"}}
    card_roles._mark_foreign_personal(gone, "u_admin")                          # a deleted AI stays "(없는 AI)"
    assert "owner_display_name" not in gone["execution"]
    monkeypatch.setattr(card_roles.availability, "lookup", lambda pid: (_ for _ in ()).throw(RuntimeError("db")))
    broken = {"execution": {"provider_id": "aip_own"}}
    card_roles._mark_foreign_personal(broken, "u_admin")                        # a failed read: shown as before
    assert broken == {"execution": {"provider_id": "aip_own"}}


# ── TC4 end to end: refused start -> node wire -> command result ─────────────

def test_a_refused_card_ai_reason_reaches_the_node_wire_and_the_command_result(env, decided, monkeypatch):
    from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch

    _sql(env["db"], "INSERT OR IGNORE INTO users (user_id, username, email, password, created_at, updated_at) "
                    "VALUES ('u_f138_owner', 'f138_owner', 'f138_owner@example.invalid', 'x', 't', 't')")
    _sql(env["db"], "UPDATE ai_providers SET owner_scope = 'user', owner_user_id = 'u_f138_owner', "
                    "name = 'F138 Owner Claude (AG)' WHERE provider_id = ?", (Y,))

    def starter(job):
        raise HTTPException(status_code=422, detail=dict(REFUSED))

    monkeypatch.setattr(node_dispatch, "_ai_starter", starter)
    key = flow(env, extra_settings=(("instruction", "omit"),))
    roles(key, execution=X, review="not_used")
    run = start(env)

    ra = one(env, key, "result")
    assert (ra["stage_state"], ra["fail_cause"]) == ("failed", "start_refused:provider_unavailable")
    assert node_run(env, key)["dispatch_error_code"] == "ai_unavailable:start_refused:provider_unavailable"
    failed = [p for _r, p in events(env, "stage_failed") if p.get("node_key") == key]
    assert len(failed) == 1 and failed[0]["fail_detail"] == REFUSED

    res = env["client"].get(f"/api/v1/flows/{FA}/runs/current", headers={"Authorization": "Bearer user:u_kim"})
    assert res.status_code == 200, res.text
    wire = next(n for n in res.json()["run"]["node_runs"] if n["node_key"] == key)
    assert wire["dispatch"]["start_failure"]["reason"] == "owner_no_project_access"
    assert wire["dispatch"]["start_failure"]["requested_provider_id"] == Y
    assert (wire.get("wait_reason") or {}).get("code") == "ai_unavailable"       # the card's AI 사용 불가 badge

    run_id = res.json()["run"]["run_id"]
    res = env["client"].get(f"/api/v1/runs/{run_id}/command-result", headers=_h())
    assert res.status_code == 200, res.text
    result = res.json()["command_result"]
    assert result["state"] == "failed"
    failure = result["failure"]
    assert failure["node_key"] == key
    assert failure["cause"] == {"reason": "owner_no_project_access", "provider_id": Y,
                                "provider_name": "F138 Owner Claude (AG)", "owner_name": "f138_owner"}
    stage_failure = next(f for f in result["failures"] if f["code"] == "stage_failed")
    assert stage_failure["detail"].endswith(": owner_no_project_access")      # the [상세] full text tells it too
    event = next(m for m in result["messages"] if m.get("event") == "failure" and m.get("code") == "stage_failed")
    assert event["cause"]["reason"] == "owner_no_project_access"
    print("F138 TC4:", json.dumps(failure["cause"], ensure_ascii=False, sort_keys=True), "| run", run.get("run_id"))


# ---- 시안 v3 (qek7riij v3): C6 / C8 / C9 / C10 and §2 -------------------------------------------------------------

@pytest.mark.parametrize("cause, owner_scope, reason", [
    ("inactive", "user", "ai_disabled"), ("inactive", "system", "system_ai_disabled"), ("deleted", None, "ai_deleted"),
    ("not_allowed_in_project", None, "ai_not_allowed"), ("personal_not_runnable", None, "personal_not_runnable"),
    ("registry_unreadable", None, "ai_check_unreadable"), ("not_selectable", None, None), (None, None, None)])
def test_v3_assignment_causes_are_told_as_the_refusal_reason_codes(cause, owner_scope, reason):
    from flowgate.ai.roles import availability
    row = {"owner_scope": owner_scope} if owner_scope else None
    assert availability.assignment_refusal_reason(cause, "aip_x", row=row if cause == "inactive" else None) == reason


def test_v3_an_unreadable_inactive_ai_is_told_as_the_personal_ai_turned_off(monkeypatch):
    from flowgate.ai.roles import availability

    def broken(_pid):
        raise RuntimeError("registry down")
    monkeypatch.setattr(availability, "lookup", broken)
    assert availability.assignment_refusal_reason("inactive", "aip_x") == "ai_disabled"


def test_v3_c6_the_refused_record_tells_its_reason_in_place_of_the_generic_detail():
    from flowgate.flow.graph.run import command_result as cr
    error = "result: admission_refused (provider_unavailable)\ndetail: The selected AI provider is not enabled for this project."
    assert cr._with_reason(error, "owner_no_project_access") == \
        "result: admission_refused (provider_unavailable)\nreason: owner_no_project_access"
    cause = {"reason": "owner_no_project_access", "provider_id": Y, "provider_name": "n", "owner_name": "o"}
    failures = [{"node_key": "gn_1", "code": "stage_failed", "cause": cause}]
    record = {"result": "admission_refused", "target_node_key": "gn_1", "requested_ai_id": Y}
    assert cr._record_refusal(record, failures) == cause
    assert cr._record_refusal({**record, "requested_ai_id": "aip_other"}, failures) is None      # another AI's refusal
    assert cr._record_refusal({**record, "target_node_key": "gn_2"}, failures) is None           # another card's
    assert cr._record_refusal({**record, "result": "call_failed"}, failures) is None


def test_v3_c8_one_refusal_of_a_card_role_and_ai_is_one_message():
    from flowgate.flow.graph.run import command_result as cr
    refused = {"result": "admission_refused", "ai_run_id": None, "target_node_key": "gn_1", "inv_role": "execution",
               "result_detail": "provider_unavailable", "requested_ai_id": Y}
    launched = {"result": "succeeded", "ai_run_id": "aiv_1", "target_node_key": "gn_1", "inv_role": "execution"}
    records = [dict(refused, inv_id="r1"), dict(refused, inv_id="r2"), dict(launched, inv_id="l1"),
               dict(refused, inv_id="r3", inv_role="review"), dict(refused, inv_id="r4", requested_ai_id="aip_z")]
    assert [r["inv_id"] for r in cr._one_refusal_each(records)] == ["r1", "l1", "r3", "r4"]
