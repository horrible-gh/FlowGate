"""Read and cleanup transport for legacy created Snapshots."""
from fastapi import APIRouter,Depends,HTTPException,Request
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.source.snapshot import request as service
from flowgate.ai.source.snapshot import materialization as materialization
from flowgate.ai.source.snapshot import access as snapshot_access
from flowgate.ai.source.repository import snapshot_requests as db
from flowgate.ai.invoke.repository import ai_invoke_runs
router=APIRouter(prefix="/api/v1/snapshots",tags=["Snapshots"])
def _error(exc): raise HTTPException(exc.status,detail={"code":exc.code,"message":exc.message})
@router.post("")
def request_snapshot(request:Request):
 raise HTTPException(410,detail={"code":"snapshot_feature_retired","message":"Legacy Snapshot requests are retired; use the live source tools"})
@router.get("/pending")
def pending(project_id:str|None=None,group_id:str|None=None,user=Depends(get_current_user)):
 service.retire_unmaterialized(materialization.SYSTEM_ACTOR_USER_ID)
 return {"ok":True,"requests":[]}
@router.get("/active")
def active(project_id:str|None=None,group_id:str|None=None,user=Depends(get_current_user)):
 # small read-model connection this UX needs and the earlier implementation/the earlier implementation did not expose —
 # db.list_created already existed for the earlier implementation's own use, nothing new is written here.
 # group_id-scoped calls refresh staleness live (bounded to one group's rows) so the
 # warning reflects the current worktree, not a value cached at materialize time.
 rows=db.list_created(project_id,group_id,user=user)
 if group_id:
  rows=[materialization.refresh_stale(row["snapshot_id"],actor=user["user_id"]) for row in rows]
 return {"ok":True,"requests":rows}
@router.get("/{snapshot_id}")
def detail(snapshot_id:str,user=Depends(get_current_user)):
 try: row=materialization.refresh_stale(snapshot_id,actor=user["user_id"])
 except service.SnapshotRequestError as exc: _error(exc)
 return {"ok":True,"request":row}

@router.post("/{snapshot_id}/materialize")
def materialize_snapshot(snapshot_id:str,user=Depends(get_current_user)):
 raise HTTPException(410,detail={"code":"snapshot_feature_retired","message":"Legacy Snapshot materialization is retired"})

@router.post("/{snapshot_id}/cleanup")
def cleanup_snapshot(snapshot_id:str,user=Depends(get_current_user)):
 try: row=materialization.cleanup(snapshot_id,user["user_id"],trigger="explicit")
 except service.SnapshotRequestError as exc: _error(exc)
 return {"ok":True,"request":row}
@router.post("/{snapshot_id}/approve")
def approve(snapshot_id:str,user=Depends(get_current_user)):
 raise HTTPException(410,detail={"code":"snapshot_feature_retired","message":"Legacy Snapshot decisions are retired"})
@router.post("/{snapshot_id}/reject")
def reject(snapshot_id:str,user=Depends(get_current_user)):
 raise HTTPException(410,detail={"code":"snapshot_feature_retired","message":"Legacy Snapshot decisions are retired"})

def _cli_context(request:Request):
 raw=request.headers.get("Authorization","").removeprefix("Bearer ").strip()
 try: token=token_service.verify(raw)
 except Exception: raise HTTPException(403,detail={"code":"snapshot_forbidden","message":"live AI worker token required"})
 from flowgate.ai.invoke import service as ai_invoke_service
 run=(ai_invoke_service.get_run_record(str(token.get("ai_run_id") or ""))
      or ai_invoke_runs.get(token.get("ai_run_id")) or {})
 try: service.validate_request_authority(token,run)
 except service.SnapshotRequestError as exc: _error(exc)
 return raw,token,run

@router.post("/cli/request")
def cli_request_snapshot(request:Request):
 raise HTTPException(410,detail={"code":"snapshot_feature_retired","message":"Legacy Snapshot requests are retired; use the live source tools"})

@router.get("/cli/{snapshot_id}/status")
def cli_snapshot_status(snapshot_id:str,request:Request):
 _raw,_token,run=_cli_context(request)
 # Re-verifies content freshness for a created snapshot; the stored stale flag alone
 # would report a disguised edit as active with current-worktree validation allowed.
 try:
  return {"ok":True,"snapshot":snapshot_access.status_metadata(run,snapshot_id)}
 except snapshot_access.SnapshotAccessError as exc:
  raise HTTPException(exc.status,detail=exc.payload("status"))

@router.post("/cli/{snapshot_id}/materialize")
def cli_materialize_snapshot(snapshot_id:str,request:Request):
 raise HTTPException(410,detail={"code":"snapshot_feature_retired","message":"Legacy Snapshot materialization is retired"})

@router.post("/cli/{snapshot_id}/access")
def cli_access_snapshot(snapshot_id:str,body:dict,request:Request):
 _raw,_token,run=_cli_context(request)
 tool_input=dict(body); tool_input["snapshot_id"]=snapshot_id
 try:
  status,payload=snapshot_access.access(run,tool_input)
 except snapshot_access.SnapshotAccessError as exc:
  status,payload=exc.status,exc.payload(str(tool_input.get("operation") or "access"))
 if status>=400: raise HTTPException(status,detail=payload)
 return payload

@router.post("/cli/{snapshot_id}/run")
def cli_run_snapshot(snapshot_id:str,request:Request):
 raise HTTPException(410,detail={"code":"snapshot_feature_retired","message":"Legacy Snapshot execution is retired"})
