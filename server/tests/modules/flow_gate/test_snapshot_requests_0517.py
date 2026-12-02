import sqlite3
from pathlib import Path
import pytest
from flowgate.ai.source.snapshot import request as service
from flowgate.ai.source.tools import api_server as api_server_tools
from flowgate.ai.source.snapshot import routes as snapshot_routes

BASE={"project_id":"p","group_id":"p.m.0001","run_id":"run","token_id":"tok","provider_id":"provider","reason":"build requires a tree","scope":"single_file","requested_paths":["server/app.py"],"purpose":"run tests","source_kind":"current_worktree"}

def test_six_request_fields_and_current_worktree_contract():
 out=service.validate_request(BASE)
 assert [out[k] for k in ("run_id","token_id","provider_id","group_id","reason","scope","requested_paths","purpose")]
 assert out["reason"] != out["purpose"]
 assert out["source_kind"]=="current_worktree"
 with pytest.raises(service.SnapshotRequestError): service.validate_request(BASE|{"source_kind":"main"})
 with pytest.raises(service.SnapshotRequestError): service.validate_request(BASE|{"source_kind":"base"})

@pytest.mark.parametrize(("scope","paths"),[("single_file",["a"]),("selected_files",["a","b"]),("directory",["d"]),("whole_source",[])])
def test_supported_scope_path_combinations(scope,paths):
 assert service.validate_request(BASE|{"scope":scope,"requested_paths":paths})["scope"]==scope

@pytest.mark.parametrize(("scope","paths"),[("single_file",[]),("selected_files",[]),("directory",["a","b"]),("whole_source",["a"])])
def test_invalid_scope_path_combinations(scope,paths):
 with pytest.raises(service.SnapshotRequestError): service.validate_request(BASE|{"scope":scope,"requested_paths":paths})

def test_reason_and_purpose_required_including_whole_source():
 for key in ("reason","purpose"):
  with pytest.raises(service.SnapshotRequestError): service.validate_request(BASE|{"scope":"whole_source","requested_paths":[],key:" "})

@pytest.mark.skip(reason="Legacy Snapshot creation, approval or execution retired by T#3")
def test_api_tool_warns_against_misuse_and_has_no_decision():
 schema=api_server_tools.SCHEMAS["request_source_snapshot"]
 assert schema["properties"]["source_kind"]["enum"]==["current_worktree"]
 assert "approve" not in schema["properties"] and "reject" not in schema["properties"]
 text=api_server_tools.DESCRIPTIONS["request_source_snapshot"]
 assert "Merge Context Tool" in text and "never creates files" in text

@pytest.mark.parametrize("dialect",["sqlite","postgres","mysql"])
def test_all_dialects_have_durable_schema_and_purpose(dialect):
 sql=(Path(__file__).parents[3]/"sql"/"migrations"/dialect/"115_snapshot_requests.sql").read_text(encoding="utf-8")
 for column in ("run_id","token_id","provider_id","group_id","reason","scope","requested_paths","purpose","source_kind","status","requested_at","approved_at","approved_by"):
  assert column in sql
 assert "current_worktree" in sql

def test_sqlite_schema_persists_pending_across_connections(tmp_path):
 path=tmp_path/"db.sqlite"; sql=(Path(__file__).parents[3]/"sql"/"migrations"/"sqlite"/"115_snapshot_requests.sql").read_text()
 with sqlite3.connect(path) as conn:
  conn.executescript(sql)
  conn.execute("INSERT INTO snapshot_requests(snapshot_id,project_id,group_id,run_id,token_id,provider_id,reason,scope,requested_paths,purpose,source_kind,status,requested_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",("s","p","g","r","t","v","reason","whole_source","[]","purpose","current_worktree","requested","now"))
 with sqlite3.connect(path) as conn:
  row=conn.execute("SELECT reason,purpose,status FROM snapshot_requests WHERE snapshot_id='s'").fetchone()
 assert row==("reason","purpose","requested")


class _Txn:
 def __enter__(self): return self
 def __exit__(self,*args): return False
class _Store:
 def transaction(self): return _Txn()

@pytest.mark.skip(reason="Legacy Snapshot creation, approval or execution retired by T#3")
def test_audit_keys_and_idempotent_decision(monkeypatch):
 row=BASE|{"snapshot_id":"s","status":"approved","requested_at":"now","approved_by":"human"}
 calls=[]
 monkeypatch.setattr(service,"get_store",lambda:_Store())
 monkeypatch.setattr(service.db,"transition",lambda *args:(row,False))
 monkeypatch.setattr(service.workflow_events,"create",calls.append)
 assert service.decide("s","approved","human")["status"]=="approved"
 assert calls==[]
 monkeypatch.setattr(service.db,"transition",lambda *args:(row,True))
 service.decide("s","approved","human")
 assert calls[0]["event_type"]=="snapshot_approved"
 import json
 meta=json.loads(calls[0]["metadata"])
 assert set(("snapshot_id","run_id","group_id","provider_id","reason","purpose","scope","requested_paths","source_kind","requested_at","approved_by")) <= set(meta)


@pytest.mark.skip(reason="Legacy Snapshot creation, approval or execution retired by T#3")
def test_human_approval_http_endpoint_materializes_to_created(monkeypatch):
 from fastapi import FastAPI
 from fastapi.testclient import TestClient
 from flowgate.account.identity.auth.middleware import get_current_user
 captured=[]
 approved=BASE|{"snapshot_id":"snap_route","status":"approved"}
 monkeypatch.setattr(snapshot_routes.service,"decide",lambda *args:approved)
 monkeypatch.setattr(
  snapshot_routes.materialization,"materialize",
  lambda snapshot_id,actor:captured.append((snapshot_id,actor)) or approved|{"status":"created"},
 )
 app=FastAPI(); app.include_router(snapshot_routes.router)
 app.dependency_overrides[get_current_user]=lambda:{"user_id":"human"}
 response=TestClient(app).post("/api/v1/snapshots/snap_route/approve",json={})
 assert response.status_code==200
 assert response.json()["request"]["status"]=="created"
 assert captured==[("snap_route","human")]


def test_active_route_lists_created_and_refreshes_stale_when_group_scoped(monkeypatch):
 created_row=BASE|{"snapshot_id":"snap_active","status":"created","stale":False}
 calls=[]
 monkeypatch.setattr(snapshot_routes.db,"list_created",lambda project_id,group_id:[created_row])
 monkeypatch.setattr(
  snapshot_routes.materialization,"refresh_stale",
  lambda snapshot_id,actor:calls.append((snapshot_id,actor)) or created_row|{"stale":True},
 )
 result=snapshot_routes.active(project_id="p",group_id="p.m.0001",user={"user_id":"human"})
 assert result["ok"] is True
 assert result["requests"][0]["stale"] is True
 assert calls==[("snap_active","human")]

 # No group scope: the cheap path — no per-row live refresh.
 calls.clear()
 result=snapshot_routes.active(project_id="p",group_id=None,user={"user_id":"human"})
 assert result["requests"]==[created_row]
 assert calls==[]
