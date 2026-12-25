from __future__ import annotations
import hashlib,hmac,os,secrets
from datetime import datetime,timezone,timedelta
from functools import wraps
import sqlalchemy as sa
from flowgate.infra.db import tables
from flowgate.infra.db.conflicts import run_again_when_lost
from flowgate.infra.db.connection import FlowGateStore,get_store
from flowgate.ai.providers.lifecycle import synchronized

SUPPORTED=[1]; ENROLLMENT_TTL=600; HEARTBEAT_INTERVAL=30; ONLINE_TTL=90
CAPS=("ai_cli","ai_api","storage")
ALL_OWNERS = object()

_a = tables.agents.c
_c = tables.agent_credentials.c
_e = tables.agent_enrollments.c
_j = tables.agent_jobs.c
_p = tables.ai_providers.c
_u = tables.users.c

class AgentError(Exception):
 def __init__(self,status,code,message,details=None): self.status=status;self.code=code;self.message=message;self.details=details or {}

def now():
 return datetime.now(timezone.utc)
def stamp(v=None):
 return (v or now()).isoformat(timespec="seconds").replace("+00:00","Z")
def secret(prefix):
 return prefix+secrets.token_urlsafe(32)
def digest(domain,raw):
 pepper=os.environ.get("FLOWGATE_AGENT_PEPPER")
 # a missing pepper is a server configuration gap, not a transient outage —
 # say which setting, never its value. Code/status stay as the published contract.
 if not pepper: raise AgentError(503,"temporarily_unavailable","Agent secret is not configured on the server (FLOWGATE_AGENT_PEPPER)",{"reason":"agent_pepper_not_configured"})
 return hmac.new(pepper.encode(),(domain+"\0"+raw).encode(),hashlib.sha256).hexdigest()
def pepper_id():
 return os.environ.get("FLOWGATE_AGENT_PEPPER_ID","primary")

def _bool(v): return bool(v)
def _workdir(v):
 """the stored remote working directory; blank means not set."""
 return (v or "").strip() or None
# per-Agent workspace cleanup policy, sent to the Agent in the heartbeat
# success response (FlowGate-Agent docs/workspace-cleanup-contract.md: default ON / 24 h, 1..720 h).
CLEANUP_DEFAULT_ENABLED=True; CLEANUP_DEFAULT_HOURS=24; CLEANUP_MIN_HOURS=1; CLEANUP_MAX_HOURS=720
def _cleanup_fields(b):
 """The cleanup fields present in b, validated. A real bool, and a whole hour count 1..720 (bool,
 float and string refused). The hours are checked even when cleanup is OFF."""
 out={}
 if "max_concurrent_jobs" in b:
  v=b["max_concurrent_jobs"]
  if type(v) is not int or not 1<=v<=32: raise AgentError(422,"validation_failed","Maximum concurrent jobs must be an integer from 1 to 32")
  out["max_concurrent_jobs"]=v
 if "workspace_cleanup_enabled" in b:
  v=b["workspace_cleanup_enabled"]
  if type(v) is not bool: raise AgentError(422,"validation_failed","Invalid Agent field",{"field":"workspace_cleanup_enabled","reason":"invalid_type"})
  out["workspace_cleanup_enabled"]=v
 if "workspace_cleanup_retention_hours" in b:
  v=b["workspace_cleanup_retention_hours"]
  if type(v) is not int: raise AgentError(422,"validation_failed","Invalid Agent field",{"field":"workspace_cleanup_retention_hours","reason":"invalid_type"})
  if not CLEANUP_MIN_HOURS<=v<=CLEANUP_MAX_HOURS: raise AgentError(422,"validation_failed","Invalid Agent field",{"field":"workspace_cleanup_retention_hours","reason":"out_of_range"})
  out["workspace_cleanup_retention_hours"]=v
 return out
def _cleanup(r):
 """The stored policy in the heartbeat shape."""
 return {"enabled":_bool(r.get("workspace_cleanup_enabled",CLEANUP_DEFAULT_ENABLED)),"retention_hours":int(r.get("workspace_cleanup_retention_hours",CLEANUP_DEFAULT_HOURS))}
SEEN_API_BASE_MAX=2048
def _reachable_base(v):
 """``v`` when it names a host other than loopback, else None."""
 from flowgate.account.settings.system.operator_base import is_loopback
 v=(v or "").strip()
 if not v or len(v)>SEEN_API_BASE_MAX or is_loopback(v): return None
 return v
def seen_api_base(aid,store=None):
 """The API base the Agent last reached this server on (its heartbeat); None before the first one."""
 r=(store or get_store())._fetch_one(sa.select(_a.seen_api_base).where(_a.agent_id==aid,_a.deleted_at.is_(None)))
 return _reachable_base((r or {}).get("seen_api_base"))
SLOT_RELEASE_GRACE_SECONDS = 60

def held_job_predicate(alias=""):
 """Shared capacity rule; server expiry is not confirmation of remote termination."""
 p = alias + "." if alias else ""
 return (f"({p}status IN ('CLAIMED','STARTED') OR "
         f"({p}status='FAILED' AND {p}end_reason IN ('remote_termination_unconfirmed','lease_expired') "
         f"AND COALESCE({p}lease_expires_at,{p}finished_at)>?))")

def held_job_cutoff(at=None):
 return ((at or now()) - timedelta(seconds=SLOT_RELEASE_GRACE_SECONDS)).isoformat(timespec="microseconds").replace("+00:00", "Z")

def _row(s,agent_id,at=None):
 return s._fetch_one(f"""SELECT a.*,
 (SELECT COUNT(*) FROM agent_jobs j WHERE j.lease_owner_agent_id=a.agent_id AND {held_job_predicate("j")}) running_jobs,
 (SELECT COUNT(*) FROM agent_jobs j WHERE j.target_agent_id=a.agent_id AND j.status='NEW' AND j.cancel_requested=FALSE) queued_jobs,
 (SELECT COUNT(*) FROM agent_credentials c WHERE c.agent_id=a.agent_id) credential_count,
 (SELECT COUNT(*) FROM agent_credentials c WHERE c.agent_id=a.agent_id AND c.revoked_at IS NULL) active_count,
 (SELECT MAX(e.expires_at) FROM agent_enrollments e WHERE e.agent_id=a.agent_id AND e.consumed_at IS NULL AND e.revoked_at IS NULL) enrollment_expires_at,
 (SELECT MAX(c.last_heartbeat_at) FROM agent_credentials c WHERE c.agent_id=a.agent_id AND c.revoked_at IS NULL) current_heartbeat_at
 FROM agents a WHERE a.agent_id=? AND a.deleted_at IS NULL""",[held_job_cutoff(at),agent_id])
def detail(r,at=None):
 if not r: return None
 cfg={k:_bool(r["configured_"+k]) for k in CAPS}
 rep={k:(None if r["reported_"+k] is None else _bool(r["reported_"+k])) for k in CAPS}
 active=int(r.get("active_count") or 0)>0; history=int(r.get("credential_count") or 0)>0
 online="not_applicable" if r["location"]=="local" else "offline"
 hb=r.get("current_heartbeat_at")
 if online=="offline" and _bool(r["enabled"]) and active and r["protocol_compatibility"]=="compatible" and hb:
  try:
   t=datetime.fromisoformat(str(hb).replace("Z","+00:00")); n=at or now()
   if t<=n<t+timedelta(seconds=ONLINE_TTL): online="online"
  except ValueError: pass
 return {"agent_id":r["agent_id"],"owner_user_id":r.get("owner_user_id"),"scope":"personal" if r.get("owner_user_id") else "system","name":r["name"],"enabled":_bool(r["enabled"]),"location":r["location"],
 "connection_mode":r["connection_mode"],"local_executable_path":r["local_executable_path"],
 # the working directory sent to this Agent's Jobs (None = not set).
 "remote_workdir":r.get("remote_workdir"),
 "workspace_cleanup_enabled":_cleanup(r)["enabled"],"workspace_cleanup_retention_hours":_cleanup(r)["retention_hours"],
 "configured_capabilities":cfg,"reported_capabilities":rep,
 "effective_capabilities":{k:rep[k] is True for k in CAPS},
 "max_concurrent_jobs":int(r.get("max_concurrent_jobs",4)),"running_jobs":int(r.get("running_jobs",0)),"queued_jobs":int(r.get("queued_jobs",0)),
 "registration_status":("registered" if active else "revoked" if history else "unregistered"),
 "credential_status":("active" if active else "revoked" if history else "none"),"has_registration_history":history,
 "enrollment_status":"pending" if r.get("enrollment_expires_at") else "none","enrollment_expires_at":r.get("enrollment_expires_at"),
 "online_status":online,"last_seen_at":r["last_seen_at"],"agent_version":r["agent_version"],"protocol_version":r["protocol_version"],
 "protocol_compatibility":r["protocol_compatibility"],"last_rejected_protocol_version":r["last_rejected_protocol_version"],
 "last_protocol_rejection_at":r["last_protocol_rejection_at"],"os":r["os"],"architecture":r["architecture"]}

def _starts_over(operation):
 """A lost MySQL/MariaDB transaction runs the whole operation again; a refusal (``AgentError``) is an answer."""
 @wraps(operation)
 def run(self,*args,**kwargs):
  return run_again_when_lost(lambda: operation(self,*args,**kwargs),store=self.s,answers=(AgentError,))
 return run

class AgentService:
 def __init__(self,store=None,*,owner_user_id=ALL_OWNERS):
  self.s=store or get_store()
  self.owner_user_id=owner_user_id
 def get(self,aid):
  r=_row(self.s,aid)
  if not r or (self.owner_user_id is not ALL_OWNERS and r.get("owner_user_id")!=self.owner_user_id):
   raise AgentError(404,"agent_not_found","Agent not found")
  return detail(r)
 def list(self):
  owned=[] if self.owner_user_id is ALL_OWNERS else [_a.owner_user_id.is_(None)] if self.owner_user_id is None else [_a.owner_user_id==self.owner_user_id]
  ids=self.s._fetch_all(sa.select(_a.agent_id).where(_a.deleted_at.is_(None),*owned).order_by(_a.agent_id))
  return [detail(_row(self.s,x["agent_id"])) for x in ids]
 def _personal_fields(self,b):
  if self.owner_user_id is ALL_OWNERS or self.owner_user_id is None: return
  if b.get("location","remote")!="remote" or b.get("local_executable_path") is not None or b.get("configured_capabilities",{}).get("storage"):
   raise AgentError(422,"validation_failed","Personal Agents support remote AI CLI and AI API only")
 def create(self,b):
  b={**b,"enabled":True,"location":"remote","connection_mode":"agent_pull","local_executable_path":None,"configured_capabilities":{"ai_cli":True,"ai_api":True,"storage":False}}
  self._personal_fields(b)
  policy=_cleanup_fields(b)
  aid="agt_"+secrets.token_urlsafe(20); ts=stamp(); c=b["configured_capabilities"]
  with self.s.transaction():
   self.s._execute(sa.insert(tables.agents).values(
    agent_id=aid,name=b["name"].strip(),enabled=b["enabled"],location=b["location"],connection_mode=b["connection_mode"],local_executable_path=b["local_executable_path"],
    configured_ai_cli=c["ai_cli"],configured_ai_api=c["ai_api"],configured_storage=c["storage"],created_at=ts,updated_at=ts,owner_user_id=None if self.owner_user_id is ALL_OWNERS else self.owner_user_id))
   workdir=_workdir(b.get("remote_workdir"))
   if workdir is not None: self.s._execute(sa.update(tables.agents).where(_a.agent_id==aid).values(remote_workdir=workdir))
   if policy: self.s._execute(sa.update(tables.agents).where(_a.agent_id==aid).values(policy))
  return self.get(aid)
 @_starts_over
 def patch(self,aid,b):
  self.get(aid)
  self._personal_fields(b)
  if "location" in b: raise AgentError(422,"validation_failed","Invalid Agent field",{"field":"location","reason":"immutable"})
  policy=_cleanup_fields(b)
  current=self.get(aid); merged={k:b.get(k,current[k]) for k in ("name","enabled","connection_mode","local_executable_path")}
  caps=b.get("configured_capabilities",current["configured_capabilities"])
  loc=current["location"]
  if (loc=="remote" and (merged["connection_mode"]!="agent_pull" or merged["local_executable_path"] is not None)) or (loc=="local" and merged["connection_mode"] is not None):
   raise AgentError(422,"validation_failed","Invalid Agent field",{"field":"connection_mode","reason":"invalid_combination"})
  with self.s.transaction():
   self.s._execute(sa.update(tables.agents).where(_a.agent_id==aid).values(
    name=merged["name"].strip(),enabled=merged["enabled"],connection_mode=merged["connection_mode"],local_executable_path=merged["local_executable_path"],
    configured_ai_cli=caps["ai_cli"],configured_ai_api=caps["ai_api"],configured_storage=caps["storage"],updated_at=stamp()))
   if "remote_workdir" in b: self.s._execute(sa.update(tables.agents).where(_a.agent_id==aid).values(remote_workdir=_workdir(b["remote_workdir"])))
   if policy: self.s._execute(sa.update(tables.agents).where(_a.agent_id==aid).values(policy))
  return self.get(aid)
 @_starts_over
 def issue(self,aid):
  self.get(aid)
  raw=secret("enr_"); ts=now(); exp=ts+timedelta(seconds=ENROLLMENT_TTL)
  with self.s.transaction():
   r=_row(self.s,aid)
   if not r: raise AgentError(404,"agent_not_found","Agent not found")
   if r["location"]!="remote" or not _bool(r["enabled"]): raise AgentError(409,"enrollment_not_allowed","Enrollment requires an enabled Remote Agent")
   self.s._execute(sa.update(tables.agent_enrollments).where(_e.agent_id==aid,_e.consumed_at.is_(None),_e.revoked_at.is_(None)).values(revoked_at=stamp(ts)))
   self.s._execute(sa.insert(tables.agent_enrollments).values(
    enrollment_id="enr_"+secrets.token_urlsafe(20),agent_id=aid,token_digest=digest("enrollment",raw),pepper_id=pepper_id(),created_at=stamp(ts),expires_at=stamp(exp)))
  return {"agent_id":aid,"enrollment_token":raw,"expires_at":stamp(exp)}
 @_starts_over
 def enroll(self,b):
  raw=secret("agc_"); d=digest("enrollment",b["enrollment_token"]); ts=stamp()
  with self.s.transaction():
   e=self.s._fetch_one(sa.select(tables.agent_enrollments,_a.enabled,_a.location).select_from(tables.agent_enrollments).join(tables.agents,_a.agent_id==_e.agent_id)
    .where(_e.token_digest==d,_e.consumed_at.is_(None),_e.revoked_at.is_(None),_e.expires_at>ts,_a.deleted_at.is_(None)))
   if not e or not _bool(e["enabled"]) or e["location"]!="remote": raise AgentError(409,"enrollment_unavailable","Enrollment token is unavailable")
   if b["protocol_version"] not in SUPPORTED: raise AgentError(409,"protocol_incompatible","Unsupported Agent protocol version",{"received_version":b["protocol_version"],"supported_versions":SUPPORTED})
   if self.s._execute_affected(sa.update(tables.agent_enrollments).where(_e.enrollment_id==e["enrollment_id"],_e.consumed_at.is_(None),_e.revoked_at.is_(None),_e.expires_at>ts).values(consumed_at=ts))!=1:
    raise AgentError(409,"enrollment_unavailable","Enrollment token is unavailable")
   self.s._execute(sa.update(tables.agent_credentials).where(_c.agent_id==e["agent_id"],_c.revoked_at.is_(None)).values(revoked_at=ts))
   self.s._execute(sa.insert(tables.agent_credentials).values(
    credential_id="agc_"+secrets.token_urlsafe(20),agent_id=e["agent_id"],credential_digest=digest("agent_credential",raw),pepper_id=pepper_id(),issued_at=ts))
  return {"agent_id":e["agent_id"],"agent_credential":raw,"protocol_version":1,"supported_protocol_versions":SUPPORTED,"heartbeat_interval_seconds":HEARTBEAT_INTERVAL,"online_ttl_seconds":ONLINE_TTL}
 def authenticate(self,raw):
  if not raw or not raw.startswith("agc_"): raise AgentError(401,"unauthorized","Invalid Agent credential")
  # a deleted Agent never authenticates, even if a credential outlived delete
  # (an enroll committing between its credential and enrollment revocations). Same for enroll above.
  r=self.s._fetch_one(sa.select(_c.credential_id,_c.agent_id,_a.enabled,_a.location,_a.owner_user_id).select_from(tables.agent_credentials).join(tables.agents,_a.agent_id==_c.agent_id)
   .where(_c.credential_digest==digest("agent_credential",raw),_c.revoked_at.is_(None),_a.deleted_at.is_(None)))
  if not r: raise AgentError(401,"unauthorized","Invalid Agent credential")
  if not _bool(r["enabled"]): raise AgentError(403,"agent_disabled","Agent is disabled")
  if r.get("owner_user_id"):
   owner=self.s._fetch_one(sa.select(_u.is_active).where(_u.user_id==r["owner_user_id"]))
   if not owner or not owner["is_active"]: raise AgentError(403,"agent_owner_inactive","Agent owner is inactive")
  return r
 @_starts_over
 def heartbeat(self,raw,b,api_base=None):
  """``api_base``: the base this heartbeat reached the server on (routes: ``operator_base.base_of_request``).
  Kept as ``seen_api_base`` when it is not loopback and differs from the stored one."""
  auth=self.authenticate(raw); ts=stamp()
  if auth["agent_id"]!=b["agent_id"]: raise AgentError(403,"agent_identity_mismatch","Agent identity does not match credential")
  if auth["location"]!="remote": raise AgentError(401,"unauthorized","Invalid Agent credential")
  incompatible=b["protocol_version"] not in SUPPORTED; policy=None
  with self.s.transaction():
   live=self.s._fetch_one(sa.select(_c.revoked_at).where(_c.credential_id==auth["credential_id"]))
   if not live or live["revoked_at"] is not None: raise AgentError(401,"unauthorized","Invalid Agent credential")
   if incompatible:
    self.s._execute(sa.update(tables.agents).where(_a.agent_id==auth["agent_id"]).values(
     protocol_compatibility='incompatible',last_rejected_protocol_version=b["protocol_version"],last_protocol_rejection_at=ts,updated_at=ts))
   else:
    c=b["reported_capabilities"]
    self.s._execute(sa.update(tables.agents).where(_a.agent_id==auth["agent_id"]).values(
     reported_ai_cli=c["ai_cli"],reported_ai_api=c["ai_api"],reported_storage=c["storage"],last_seen_at=ts,agent_version=b["agent_version"],protocol_version=b["protocol_version"],os=b["os"],architecture=b["architecture"],
     protocol_compatibility='compatible',last_rejected_protocol_version=None,last_protocol_rejection_at=None,updated_at=ts))
    self.s._execute(sa.update(tables.agent_credentials).where(_c.credential_id==auth["credential_id"]).values(last_heartbeat_at=ts))
    # the authenticated Agent's latest stored policy, success response only.
    policy_row=self.s._fetch_one(sa.select(_a.workspace_cleanup_enabled,_a.workspace_cleanup_retention_hours,_a.max_concurrent_jobs,_a.seen_api_base).where(_a.agent_id==auth["agent_id"]))
    seen=_reachable_base(api_base)
    if seen is not None and policy_row.get("seen_api_base")!=seen:
     self.s._execute(sa.update(tables.agents).where(_a.agent_id==auth["agent_id"]).values(seen_api_base=seen))
    policy=_cleanup(policy_row)
    capacity=int(policy_row["max_concurrent_jobs"])
  if incompatible: raise AgentError(409,"protocol_incompatible","Unsupported Agent protocol version",{"received_version":b["protocol_version"],"supported_versions":SUPPORTED})
  return {"accepted":True,"agent_id":auth["agent_id"],"server_time":ts,"protocol_version":SUPPORTED[0],"heartbeat_interval_seconds":HEARTBEAT_INTERVAL,"online_ttl_seconds":ONLINE_TTL,"workspace_cleanup":policy,"max_concurrent_jobs":capacity}
 @_starts_over
 def revoke(self,aid):
  self.get(aid); ts=stamp()
  with self.s.transaction():
   self.s._execute(sa.update(tables.agent_credentials).where(_c.agent_id==aid,_c.revoked_at.is_(None)).values(revoked_at=ts))
   self.s._execute(sa.update(tables.agent_enrollments).where(_e.agent_id==aid,_e.consumed_at.is_(None),_e.revoked_at.is_(None)).values(revoked_at=ts))
  return self.get(aid)
 @_starts_over
 @synchronized
 def delete(self,aid):
  """Registration history does not block deletion. The row, its ID and
  every history row stay (credentials RESTRICT, enrollments CASCADE); deleted_at takes it off the
  list. Its credential and pending token are revoked in the same transaction (as revoke() does),
  so the deleted Agent can no longer connect or take Jobs."""
  self.get(aid); ts=stamp()
  with self.s.transaction():
   if self.s._fetch_one(sa.select(_p.provider_id).where(_p.target_agent_id==aid)): raise AgentError(409,"agent_in_use","Agent is referenced by an AI connection")
   if self.s._fetch_one(sa.select(_j.job_id).where(sa.or_(sa.and_(_j.lease_owner_agent_id==aid,_j.status.in_(["CLAIMED","STARTED"])),sa.and_(_j.target_agent_id==aid,_j.status=="NEW")))):
    raise AgentError(409,"agent_has_active_jobs","Agent has Jobs in progress; delete it after they finish")
   self.s._execute(sa.update(tables.agent_credentials).where(_c.agent_id==aid,_c.revoked_at.is_(None)).values(revoked_at=ts))
   self.s._execute(sa.update(tables.agent_enrollments).where(_e.agent_id==aid,_e.consumed_at.is_(None),_e.revoked_at.is_(None)).values(revoked_at=ts))
   self.s._execute(sa.update(tables.agents).where(_a.agent_id==aid,_a.deleted_at.is_(None)).values(deleted_at=ts,updated_at=ts))
