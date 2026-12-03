"""> the earlier implementation -> the earlier implementation, real SQLite/migrations/inbox/Graph; external AI is a recorder."""
import copy
import hashlib
import json
import sqlite3
import pytest

from test_result_slot_flow_0145 import env, db_path, decided, wired
from test_fg_ai_roles_l2_assignment import FA, X, B, flow, roles, start, line_doc, node_run, one, starts, _sql
from test_fg_card_settings import _h, _doc, node, edge
from test_fg_card_settings_review import _run_ended, _executions_ended
from test_fg_command_review_0125 import completions, fork_join, _pass
from test_fg_revision_adoption_precheck_0010 import document_write_ports
from test_latest_definition_0145 import draft_body, put
from flowgate.workspace.document.repository import documents
from flowgate.workspace.project.repository import groups
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.source import auth_outbound
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.store import run_store, definition_store
from flowgate.flow.card.document_edit.chat import authz as chat_authz
from flowgate.flow.card.document_edit.rules import guards
from flowgate.flow.graph.read import authz, routes
from flowgate.flow.graph.run.execution import store as execution_store

pytestmark = pytest.mark.usefixtures("fork_join", "completions", "document_write_ports")
FOREIGN = "flowgate.v02.9898"


def digest(env):
    # Digest only: assertion output must never contain token hashes or execution lease secrets.
    with sqlite3.connect(env["db"]) as conn:
        return hashlib.sha256("\n".join(conn.iterdump()).encode()).hexdigest()


def headers(issue):
    return {"Authorization": "Bearer " + issue["raw_token"]}


def get(env, issue, resource="canvas", flow_id=FA, query=""):
    return env["client"].get(f"/api/v2/ai/flows/{flow_id}/{resource}" + query, headers=headers(issue))


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def active(env, decided, wired, monkeypatch, starts):
    from flowgate.flow.graph.http import envelope
    from flowgate.workspace.document.inbox import routes as inbox_routes
    env["client"].app.include_router(routes.router)
    env["client"].app.include_router(inbox_routes.router, prefix="/flowgate")
    original_verify = envelope.verify_bearer
    monkeypatch.setattr(envelope, "verify_bearer", lambda req: original_verify(req)
                        if req.headers.get("Authorization", "").startswith("Bearer user:")
                        else auth_outbound.verify_bearer(req))
    monkeypatch.setattr(guards, "has_permission", lambda *a: True)
    from flowgate.account.identity.rbac import permission as permission_service
    permission_service.clear_all_cache()
    # a fixed role that reads documents (project roles are the four fixed roles)
    _sql(env["db"], "INSERT INTO user_project_roles(user_id,project_id,role_id,granted_at) VALUES (\'u_kim\',\'flowgate\',\'role_viewer\',\'t\')")
    key = flow(env, doc_type="N", extra_settings=(("instruction","omit"),("review_count",1)))
    roles(key, "not_used", X, B)
    graph = start(env)
    writer = one(env, key, "result")
    report = line_doc(env, key, "report")
    worker = token_service.issue("flowgate", FA, "edit", report, "u_kim", provider_id=X, ai_run_id="ai-read-worker")
    with_flow_guard(FA, lambda: run_store.map_token(worker["token_id"], graph["run_id"], key, "result",
                                                   map_kind=run_store.MAP_AI_START))
    execution_store.acquire(writer["intent_exec_id"], "ai-read-worker")
    chat_doc = _doc(FA,80,"CH")
    chat = token_service.issue("flowgate", FA, "chat", chat_doc, "u_kim", ai_run_id="ai-read-chat")
    live = {}
    for issue, kind, doc_id, run_id in ((worker,"edit",report,"ai-read-worker"),(chat,"chat",chat_doc,"ai-read-chat")):
        live[run_id] = dict(run_id=run_id, project_id="flowgate", group_id=FA, issued_to="u_kim",
                           action_scope=kind, mode="single", module="v02", doc_ref=doc_id,
                           current_token_id=issue["token_id"], status="running",
                           graph_exec_id=writer["intent_exec_id"] if kind=="edit" else None)
    from flowgate.ai.invoke import service as ai_invoke_service
    monkeypatch.setattr(ai_invoke_service, "get_run_record", lambda run_id: live.get(run_id))
    groups.create(dict(group_id=FOREIGN,project_id="flowgate",module="v02",title="FOREIGN_MARKER",status="OPEN"))
    foreign_doc = _doc(FOREIGN,1,"R")
    documents.update(foreign_doc, {"title":"FOREIGN_TITLE_MARKER"})
    documents.update(FA+".0001-R", {"triggered_by":foreign_doc})
    return env,key,graph,writer,worker,chat,live


def test_reads_are_observational_and_isolate_worker_and_foreign_relations(active, monkeypatch):
    env,key,graph,writer,worker,chat,live = active
    from flowgate.flow.graph.canvas import canvas as canvas_service
    from flowgate.flow.graph.engine.run import service as run_service, result_binder
    from flowgate.flow.graph.ports import card_settings_ports
    called = []
    for module, name in ((canvas_service,"ensure_identity"),(result_binder,"reconcile_if_needed"),
                         (run_service,"settle_if_needed"),(card_settings_ports,"reconcile_stage")):
        monkeypatch.setattr(module, name, lambda *a, name=name: called.append(name))
    before = digest(env)
    events = len(env["events"])
    chat_canvas = ok(get(env,chat))
    worker_canvas = ok(get(env,worker))
    chat_current = ok(get(env,chat,"runs/current"))
    worker_current = ok(get(env,worker,"runs/current"))
    expected_flow = {k: groups.get_by_id(FA).get(k) for k in
                     ("title", "module", "status", "created_at", "updated_at")}
    assert chat_canvas["flow"] == worker_canvas["flow"] == expected_flow
    from flowgate.ai.prompt import display_names    # v02test.0077: how the AI names the Flow / cards
    assert chat_canvas["flow_name"] == display_names.flow_name(FA, expected_flow["title"])
    assert chat_canvas["flow_name"].startswith("F") and chat_canvas["naming"] == display_names.NAMING_RULE
    for n in chat_canvas["nodes"] + worker_canvas["nodes"]:
        assert n["card_name"] == display_names.card_name(n["card_ref"], n.get("title"))
    assert len(chat_canvas["nodes"]) >= 2
    assert [n["node_key"] for n in worker_canvas["nodes"]] == [key]
    assert [n["node_key"] for n in worker_current["run"]["node_runs"]] == [key]
    assert worker_current["scope"]["attempt_id"] == writer["attempt_id"]
    assert worker_canvas["graph"] is None and worker_canvas["edges"] == []
    root = next(n["node_key"] for n in chat_canvas["nodes"] if n["node_key"] != key)
    assert root not in json.dumps(worker_current)
    for body in (chat_canvas, worker_canvas, chat_current, worker_current):
        text = json.dumps(body)
        assert FOREIGN not in text and "FOREIGN_TITLE_MARKER" not in text
        assert all(s not in text for s in ("raw_token","lease_token","lease_expires_at","token_hash","stage_assignments","dispatch"))
        assert "capabilities" not in body
    assert chat_canvas["chat_mode"] == chat_current["chat_mode"] == "read_only"
    assert "chat_mode" not in worker_canvas and "chat_mode" not in worker_current
    assert called == [] and len(env["events"]) == events and digest(env) == before


@pytest.mark.parametrize(("setting", "lose_claim", "expected"), [
    ("execute", False, "execute"),
    ("edit", False, "edit"),
    ("edit_once", False, "edit_once"),
    ("edit_once", True, "read_only"),
])
def test_graph_reads_report_applied_chat_mode(active, monkeypatch, setting, lose_claim, expected):
    from flowgate.interaction.chat.repository import user_chat_source_access
    from flowgate.flow.graph.ports import graph_execution_hooks

    env, _, _, _, _, _, live = active
    run = live["ai-read-chat"]
    call = graph_execution_hooks.call

    def graph_hook(action, *args, **kwargs):
        # Issue each chat mode with the active Graph fixture already in place.
        if action != "chat_source_refusal":
            return call(action, *args, **kwargs)

    monkeypatch.setattr(graph_execution_hooks, "call", graph_hook)
    user_chat_source_access.upsert("u_kim", "flowgate", FA, setting, "now")
    if lose_claim:
        claim = user_chat_source_access.claim

        def lose_to_setting_change(user_id, project_id, group_id, token_id, claimed_at, updated_at):
            user_chat_source_access.upsert(user_id, project_id, group_id, "read_only", updated_at)
            return claim(user_id, project_id, group_id, token_id, claimed_at, updated_at)

        monkeypatch.setattr(user_chat_source_access, "claim", lose_to_setting_change)
    chat = token_service.issue("flowgate", FA, "chat", run["doc_ref"], "u_kim", ai_run_id=run["run_id"])
    run["current_token_id"] = chat["token_id"]
    if chat["one_shot_claimed"]:
        run["chat_edit_once_token_id"] = chat["token_id"]
        assert user_chat_source_access.commit("u_kim", "flowgate", FA, chat["token_id"], "now") == "COMMITTED"
    # A later setting change is independent of the issued token.
    user_chat_source_access.upsert("u_kim", "flowgate", FA, "read_only", "now")
    before = digest(env)
    for resource in ("canvas", "runs/current"):
        body = ok(get(env, chat, resource))
        assert body["chat_mode"] == expected
        assert "capabilities" not in body
    assert digest(env) == before


def test_real_tokens_v1_contract_and_all_refusals_preserve_database(active):
    env,key,graph,writer,worker,chat,live = active
    before = digest(env)
    for issue in (chat,worker):
        for resource in ("canvas","runs/current"):
            response = env["client"].get(f"/api/v1/flows/{FA}/{resource}",headers=headers(issue))
            assert response.status_code == 403 and response.json()["error"]["code"] == "token_kind_not_allowed"
            for target in (FOREIGN,"different.v02.9999","flowgate.v02.9999"):
                response = get(env,issue,resource,target)
                assert response.status_code == 403 and response.json()["error"]["code"] == "flow_access_denied"
        for method, path in (("put","canvas/layout"),("put","graph/draft"),("post","runs")):
            response = getattr(env["client"],method)(f"/api/v1/flows/{FA}/{path}",json={},headers=headers(issue))
            assert response.status_code == 403
        for method in ("post","put","patch","delete"):
            response = getattr(env["client"],method)(f"/api/v2/ai/flows/{FA}/canvas",headers=headers(issue))
            assert response.status_code == 405
    assert digest(env) == before
    # Existing user read paths still succeed.
    for resource in ("canvas","runs/current"):
        assert env["client"].get(f"/api/v1/flows/{FA}/{resource}",headers=_h()).status_code == 200


def test_real_worker_fences_and_revocation(active):
    env,key,graph,writer,worker,chat,live = active
    changes = [
        ("UPDATE graph_run_token_map SET attempt_id=NULL WHERE token_id=?", (worker["token_id"],),
         "UPDATE graph_run_token_map SET attempt_id=? WHERE token_id=?", (writer["attempt_id"],worker["token_id"]), 403),
        ("UPDATE graph_attempt_runs SET cancel_requested_at='x' WHERE exec_id=?", (writer["intent_exec_id"],),
         "UPDATE graph_attempt_runs SET cancel_requested_at=NULL WHERE exec_id=?", (writer["intent_exec_id"],), 409),
        ("UPDATE graph_node_attempts SET status='invalidated',active_node_key=NULL WHERE attempt_id=?", (writer["attempt_id"],),
         "UPDATE graph_node_attempts SET status='active',active_node_key=? WHERE attempt_id=?", (key,writer["attempt_id"]), 409)]
    for sql,args,restore,values,status in changes:
        _sql(env["db"],sql,args)
        before=digest(env)
        assert get(env,worker).status_code == status
        assert digest(env)==before
        _sql(env["db"],restore,values)
    from flowgate.account.identity.rbac import permission as permission_service
    _sql(env["db"],"DELETE FROM user_project_roles WHERE user_id=\'u_kim\' AND role_id=\'role_viewer\'")
    # the token owner is a system administrator (who holds everything): take the flag and any
    # workspace value away as well, so the owner really holds no read on the project
    _sql(env["db"],"UPDATE users SET is_admin=0, authz_version=authz_version+1 WHERE user_id=\'u_kim\'")
    members=_sql(env["db"],"SELECT workspace_id, role FROM workspace_members WHERE user_id=\'u_kim\'")
    _sql(env["db"],"DELETE FROM workspace_members WHERE user_id=\'u_kim\'")
    permission_service.invalidate_cache("u_kim","flowgate")
    before=digest(env)
    assert get(env,chat).status_code==get(env,worker).status_code==403
    assert digest(env)==before
    _sql(env["db"],"INSERT INTO user_project_roles(user_id,project_id,role_id,granted_at) VALUES (\'u_kim\',\'flowgate\',\'role_viewer\',\'t\')")
    for member in members or []:
        _sql(env["db"],"INSERT INTO workspace_members(workspace_id,user_id,role,created_at,updated_at) VALUES (?,\'u_kim\',?,\'t\',\'t\')",
             (member["workspace_id"], member["role"]))
    _sql(env["db"],"UPDATE users SET is_admin=1, authz_version=authz_version+1 WHERE user_id=\'u_kim\'")
    permission_service.invalidate_cache("u_kim","flowgate")
    live["ai-read-chat"]["status"]="cancelling"
    assert get(env,chat).status_code == 409
    live["ai-read-chat"]["status"]="finished"
    assert get(env,chat).status_code == 409
    live["ai-read-chat"]["status"]="running"
    token_service.revoke(chat["token_id"],reason="test")
    before=digest(env)
    assert get(env,chat).status_code == 401
    assert digest(env)==before


def test_result_save_review_completion_latest_card_then_ai_status(active, monkeypatch, starts):
    env,key,graph,writer,worker,chat,live = active
    foreign_before = _sql(env["db"],"SELECT * FROM documents WHERE group_id=?",(FOREIGN,))
    worker_before = ok(get(env,worker,"runs/current"))
    assert worker_before["run"]["node_runs"][0]["status"] == "open"
    report = line_doc(env,key,"report")
    from flowgate.flow.card.document_edit.write.body import read_body_bytes
    header = read_body_bytes(documents.get_by_id(report)).text
    response = env["client"].post("/flowgate/api/v1/inbox", headers=headers(worker), json={
        "action":"edit","project":"flowgate","module":"v02","group_name":FA,"doc_id":report,
        "expected_revision":0,"edit_reason":"worker_self","content":header+"# Isolated result\n\nReviewed evidence.\n"})
    saved=ok(response)
    assert saved["doc_id"]==report and saved["revision_no"]==1
    assert node_run(env,key)["result_doc_id"]==line_doc(env,key,"report")==report
    assert get(env,worker).status_code==401  # consumption never grants subsequent reads
    _executions_ended()
    live["ai-read-worker"]["status"]="finished"
    _run_ended("ai-read-worker", action_scope="edit",doc_ref=report,provider_id=X,graph_exec_id=writer["intent_exec_id"])
    rr=one(env,key,"result_review",1)
    assert rr is not None and rr["verdict"] is None
    assert _sql(env["db"],"SELECT * FROM graph_card_completions")==[]
    state=ok(get(env,chat,"runs/current"))
    assert next(n for n in state["run"]["node_runs"] if n["node_key"]==key)["status"]=="review"
    _pass(env,key,1,report,"ai-read-review")
    completion=_sql(env["db"],"SELECT * FROM graph_card_completions WHERE node_key=?",(key,))[0]
    assert completion["status"]=="applied"
    assert node_run(env,key)["status"]=="done"
    assert run_store.active_attempt_id(graph["run_id"],key) is None
    refreshed=ok(get(env,chat))
    assert next(n for n in refreshed["nodes"] if n["node_key"]==key)["node_run"]["status"]=="done"
    # Latest definition can gain a new card without rewriting the completed execution.
    old_run=copy.deepcopy(run_store.run_by_id(graph["run_id"]))
    body=draft_body(definition_store.revision(FA,1))
    body["nodes"].append(node("tmp_after_completion","T"))
    # F116-2 card attach rule: the new card follows the completed card (the line end); the root, whose next card has
    # run, takes no new card.
    body["edges"].append(edge("tmp_new_edge",key,"tmp_after_completion"))
    added=ok(put(env,body))["key_map"]["tmp_after_completion"]
    response=env["client"].post(f"/api/v1/flows/{FA}/graph/revisions",
        json={"draft_version":1,"base_revision_no":1},headers=_h())
    assert response.status_code==201,response.text
    before=digest(env)
    latest=ok(get(env,chat))
    current=ok(get(env,chat,"runs/current"))
    assert latest["view"]["revision_no"]==2 and added in {n["node_key"] for n in latest["nodes"]}
    assert current["run"]["revision_no"]==1
    assert next(n for n in current["run"]["node_runs"] if n["node_key"]==key)["status"]=="done"
    assert run_store.run_by_id(graph["run_id"])==old_run
    assert _sql(env["db"],"SELECT * FROM graph_card_completions WHERE node_key=?",(key,))[0]==completion
    assert _sql(env["db"],"SELECT * FROM documents WHERE group_id=?",(FOREIGN,))==foreign_before
    assert digest(env)==before


@pytest.mark.parametrize("case", ["cancelled", "foreign_execution", "ordinary_edit", "stale_attempt"])
def test_result_edit_cancelled_or_unrelated_end_never_completes(active, case):
    env,key,graph,writer,worker,chat,live = active
    report=line_doc(env,key,"report")
    from flowgate.flow.card.document_edit.write.body import read_body_bytes
    header=read_body_bytes(documents.get_by_id(report)).text
    saved=env["client"].post("/flowgate/api/v1/inbox",headers=headers(worker),json={
        "action":"edit","project":"flowgate","module":"v02","group_name":FA,"doc_id":report,
        "expected_revision":0,"edit_reason":"worker_self","content":header+"# Result\n\nPending review.\n"})
    assert saved.status_code==200,saved.text
    _executions_ended()
    ending=dict(action_scope="edit",doc_ref=report,provider_id=X,graph_exec_id=writer["intent_exec_id"])
    if case=="cancelled":
        ending.update(end_reason="cancelled",stop_code="cancelled")
    elif case=="foreign_execution":
        ending["graph_exec_id"]="unrelated-execution"
    elif case=="ordinary_edit":
        ending["graph_exec_id"]=None
    else:
        _sql(env["db"],"UPDATE graph_node_attempts SET status='invalidated',active_node_key=NULL WHERE attempt_id=?",
             (writer["attempt_id"],))
    _run_ended("ai-read-worker",**ending)
    assert one(env,key,"result_review",1) is None
    assert _sql(env["db"],"SELECT * FROM graph_card_completions")==[]
    assert node_run(env,key)["status"]=="review"
    assert documents.get_by_id(report)["revision_no"]==1
