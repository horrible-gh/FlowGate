"""Authentication API including per-login session management."""
import logging
from datetime import datetime,timezone
from typing import Optional
import jwt
import sqlalchemy as sa
from urllib.parse import urlsplit
from fastapi import APIRouter,Depends,HTTPException,Request,Response
from pydantic import BaseModel
from flowgate.account.identity.repository import users as db_users
from flowgate.account.identity.auth.backup_codes import generate_codes,hash_codes,store_codes,store_hashes,verify_backup_code
from flowgate.account.identity.auth.jwt_service import create_access_token,create_refresh_token,create_temp_token,decode_token,decode_token_no_verify_exp
from flowgate.account.identity.auth.middleware import get_current_user,get_current_user_allowing_password_change,verify_token,verify_token_allowing_password_change
from flowgate.account.identity.auth import os_auth
from flowgate.account.identity.auth.password import hash_password,validate_password,verify_password
from flowgate.account.identity.auth.token_store import blacklist_token,get_refresh_token,revoke_refresh_token,rotate_refresh_token,store_refresh_token
from flowgate.account.identity.auth.session_store import create_request_session,create_session,get_session,list_active_sessions,revoke_all_sessions,revoke_other_sessions,revoke_session,touch_session
from flowgate.account.identity.auth.totp_service import TOTP_LOCK_MAX_ATTEMPTS,TOTP_LOCK_MINUTES,encrypt_totp_secret,generate_totp_secret,get_totp_provisioning_uri,verify_totp_code
from flowgate.account.settings.system import security_policy as _security
from flowgate.infra.db import tables
from flowgate.infra.observability import current_request_id
router=APIRouter()
# every handler here does sync DB work (and login/
# password_change run bcrypt, ~100ms+ of CPU), so they are plain `def` — FastAPI
# runs them in the threadpool instead of blocking the event loop.
def _now_utc():return datetime.now(timezone.utc)
def _roles(uid):
    try:
        from flowgate.infra.db.connection import get_store
        return [r["role_name"] for r in get_store()._fetch_all(
            sa.select(tables.roles.c.role_name).distinct()
            .join(tables.user_project_roles,tables.roles.c.role_id==tables.user_project_roles.c.role_id)
            .where(tables.user_project_roles.c.user_id==uid))]
    except Exception:return []
def _tokens(user,request):
    if not user.get("is_active"):raise HTTPException(403,"account_inactive")
    if user.get("auth_source") == "os":_os_audit(user,"success")
    uid=user["user_id"]; sid=create_request_session(uid,request); roles=_roles(uid)
    # The last successful sign-in, shown per user.
    db_users.update(uid,{"last_login_at":_now_utc().isoformat(timespec="seconds")})
    access,_=create_access_token(uid,user["username"],roles,bool(user.get("is_admin")),sid=sid)
    refresh,jti,expires=create_refresh_token(uid,sid=sid); store_refresh_token(jti,uid,expires,sid)
    return {"access_token":access,"refresh_token":refresh,"token_type":"bearer","first_login_required":bool(user.get("first_login_required")),"user":{"user_id":uid,"username":user["username"],"email":_public_email(user),"auth_source":user.get("auth_source","local")}}
def _lock(user,prefix):
    value=user.get(prefix+"_locked_until")
    if value:
        until=datetime.fromisoformat(value)
        if until.tzinfo is None:until=until.replace(tzinfo=timezone.utc)
        if _now_utc()<until:raise HTTPException(423,{"code":"account_locked","locked_until":value})
def _failed(user,prefix):
    from datetime import timedelta
    # Sign-in lockout: attempts and lock time come from the policy.
    attempts,minutes=_security.lock_rule()
    count=(user.get(prefix+"_failed_count") or 0)+1; values={prefix+"_failed_count":count}
    if count>=attempts:values[prefix+"_locked_until"]=(_now_utc()+timedelta(minutes=minutes)).isoformat(timespec="seconds")
    db_users.update(user["user_id"],values)
def _reset(uid,prefix):db_users.update(uid,{prefix+"_failed_count":0,prefix+"_locked_until":None})
class LoginRequest(BaseModel):username:str; password:str; locale:str="en"
class TotpVerifyRequest(BaseModel):temp_token:str; code:str
class TotpBackupRequest(BaseModel):temp_token:str; backup_code:str
class RefreshRequest(BaseModel):refresh_token:str
class LogoutRequest(BaseModel):refresh_token:Optional[str]=None
class PasswordChangeRequest(BaseModel):current_password:Optional[str]=None; new_password:str
class TotpEnrollRequest(BaseModel):temp_token:str
class InviteAcceptRequest(BaseModel):token:str; password:str
@router.post("/login")
def login(request:Request,body:LoginRequest):
    user=db_users.get_by_username(body.username) or (db_users.get_by_email(body.username) if "@" in body.username else None)
    if not user:raise HTTPException(400,"invalid_credentials")
    _lock(user,"login")
    if user.get("auth_source", "local") != "local" or not verify_password(body.password,user.get("password","")):_failed(user,"login"); raise HTTPException(400,"invalid_credentials")
    return _finish_login(user,request)

def _finish_login(user,request):
    _reset(user["user_id"],"login")
    if not user.get("is_active"):raise HTTPException(403,"account_inactive")
    if user.get("totp_secret"):
        token,_=create_temp_token(user["user_id"]); return {"totp_required":True,"temp_token":token}
    # Two-factor authentication: a user the policy covers and whose grace
    # period is over enrols before any token is issued (POST /totp/enroll, then /totp/verify).
    if _security.tfa_enrollment_due(user):
        token,_=create_temp_token(user["user_id"]); return {"totp_setup_required":True,"temp_token":token}
    return _tokens(user,request)
def _public_email(user):
    return db_users.public_email(user.get("email"))

def _os_audit(user,outcome):
    # Anonymous failures must not create unbounded rows with target='unknown'.
    if not user or user.get("auth_source") != "os" or not user.get("user_id"):
        return
    try:
        from flowgate.infra.db.connection import get_store
        from flowgate.account.identity.rbac.mutation import audit
        # Only internal IDs and fixed codes; never log credentials or exception text.
        audit(get_store(),{"user_id":user["user_id"]},"auth.os_login."+outcome,user["user_id"])
    except Exception:
        # Audit storage failure must not replace the authentication response.
        logging.getLogger("flowgate.auth.os").warning("OS login audit write failed")

@router.get("/login-options")
def login_options(request:Request,response:Response):
    _allow_install_probe(request,response)
    return {"os_login":os_auth.available(),"admin_setup_failed":_admin_setup_failed()}

def _allow_install_probe(request,response):
    # The install wizard, still open on the old port, reads this on the new port of the same host.
    origin=request.headers.get("origin") or ""
    try:
        o=urlsplit(origin);host=urlsplit("//"+(request.headers.get("host") or "")).hostname
    except ValueError:return
    if o.scheme in("http","https") and o.hostname and o.hostname==host and not o.path:
        response.headers["Access-Control-Allow-Origin"]=origin
        response.headers["Vary"]="Origin"

def _admin_setup_failed():
    # The install wizard's administrator could not be created at start.
    try:
        import install_admin
        return install_admin.setup_failed()
    except Exception:
        return False

@router.post("/os-login")
def os_login(request:Request,body:LoginRequest):
    user=None
    try:
        if not os_auth.available():raise HTTPException(503,"os_login_unavailable")
        try:name=os_auth.normalize_username(body.username)
        except ValueError:raise HTTPException(400,"invalid_credentials") from None
        user=db_users.get_by_username(name)
        if not user or user.get("auth_source") != "os":
            user=None
        if user is not None:_lock(user,"login")
        # Use the same host authentication work for every valid account name, even
        # without a FlowGate OS registration. A successful host login alone never
        # creates a user or grants a session. This removes the registration-based
        # fast rejection (including PAM's failed-authentication delay).
        try:accepted=os_auth.authenticate(name,body.password)
        except os_auth.Unavailable:raise HTTPException(503,"os_login_unavailable") from None
        if user is None:raise HTTPException(400,"invalid_credentials")
        if not accepted:
            _failed(user,"login")
            raise HTTPException(400,"invalid_credentials")
        result=_finish_login(user,request)
        if result.get("temp_token"):_os_audit(user,"primary_accepted")
        return result
    except HTTPException as exc:
        _os_audit(user,"unavailable" if exc.status_code == 503 else "failed")
        raise

def _temp_user(token):return _temp_payload(token)[0]
def _temp_payload(token):
    try:payload=decode_token(token)
    except jwt.ExpiredSignatureError:raise HTTPException(401,"token_expired")
    except jwt.InvalidTokenError:raise HTTPException(401,"token_expired")
    if payload.get("type")!="temp" or not payload.get("totp_pending"):raise HTTPException(401,"token_expired")
    user=db_users.get_by_id(payload.get("sub"))
    if not user:raise HTTPException(401,"token_expired")
    if not user.get("is_active"):raise HTTPException(403,"account_inactive")
    return user,payload
@router.post("/totp/verify")
# The login page posts the code to /auth/totp; both paths are the same verification.
@router.post("/totp")
def totp_verify(request:Request,body:TotpVerifyRequest):
    user,payload=_temp_payload(body.temp_token); _lock(user,"totp")
    # A pending enrolment (token from /totp/enroll) is checked against its own secret and saved
    # only once the code matches; a user who already has a confirmed secret is checked against it.
    pending=None if user.get("totp_secret") else payload.get("totp_enroll")
    secret=user.get("totp_secret") or (pending or {}).get("secret")
    if not verify_totp_code(secret,body.code):_failed(user,"totp"); raise HTTPException(401,"invalid_code")
    if pending:
        from flowgate.infra.db.connection import get_store
        with get_store().transaction():
            store_hashes(user["user_id"],pending.get("backup_codes") or []); db_users.update(user["user_id"],{"totp_secret":secret})
    _reset(user["user_id"],"totp"); return _tokens(user,request)
@router.post("/totp/backup")
def totp_backup(request:Request,body:TotpBackupRequest):
    user=_temp_user(body.temp_token); _lock(user,"totp")
    if not _security.recovery_codes_enabled():raise HTTPException(403,"recovery_codes_disabled")
    # Backup codes stand in for a confirmed authenticator only; they never complete an enrolment.
    if not user.get("totp_secret"):raise HTTPException(409,"totp_not_enrolled")
    if not verify_backup_code(user["user_id"],body.backup_code):_failed(user,"totp"); raise HTTPException(401,"invalid_backup_code")
    _reset(user["user_id"],"totp"); return _tokens(user,request)
@router.post("/totp/setup")
def totp_setup(request:Request,current_user:dict=Depends(get_current_user)):
    secret=generate_totp_secret(); db_users.update(current_user["user_id"],{"totp_secret":encrypt_totp_secret(secret)}); codes=_issue_backup_codes(current_user["user_id"])
    return {"qr_uri":get_totp_provisioning_uri(secret,current_user.get("username",current_user["user_id"])),"backup_codes":codes,"secret_masked":secret[:4]+"****"}
def _issue_backup_codes(uid):
    # Recovery codes disabled in system security settings: no codes are issued (and /totp/backup refuses).
    if not _security.recovery_codes_enabled():return []
    codes=generate_codes(); store_codes(uid,codes); return codes
@router.post("/totp/enroll")
def totp_enroll(body:TotpEnrollRequest):
    """Enrolment required by the 2FA policy at sign-in: the temp token from /login stands in for
    a session. The secret is shown once in full (no QR renderer on the login page); the user then
    confirms a code through /totp/verify with the temp_token this returns.

    Nothing is saved here: the encrypted secret and the backup-code hashes travel in that signed,
    short-lived token and are written only when /totp/verify accepts a code. An enrolment that is
    left (page closed, Back, lost response, token expired) leaves the user unenrolled, so the next
    sign-in asks for enrolment again with a new secret."""
    user=_temp_user(body.temp_token)
    if user.get("totp_secret"):raise HTTPException(409,"totp_already_enrolled")
    if not _security.tfa_required(user):raise HTTPException(409,"totp_not_required")
    secret=generate_totp_secret(); codes=generate_codes() if _security.recovery_codes_enabled() else []
    token,_=create_temp_token(user["user_id"],{"totp_enroll":{"secret":encrypt_totp_secret(secret),"backup_codes":hash_codes(codes)}})
    return {"qr_uri":get_totp_provisioning_uri(secret,user.get("username",user["user_id"])),"secret":secret,"backup_codes":codes,"temp_token":token}
@router.get("/invite")
def invite_info(token:str):
    from flowgate.account.identity.users.system_users import find_invited
    row=find_invited(token)
    if not row:raise HTTPException(404,"invite_invalid")
    return {"username":row["username"],"email":_public_email(row)}
@router.post("/invite/accept")
def invite_accept(body:InviteAcceptRequest):
    from flowgate.account.identity.users.system_users import SystemUserError,accept_invite
    try:return accept_invite(body.token,body.password)
    except SystemUserError as exc:
        if exc.code=="invalid_password_policy":raise HTTPException(400,{"code":"invalid_password_policy","violations":validate_password(body.password)})
        raise HTTPException(exc.status,exc.code)
# every refused refresh leaves one WARNING line with a reason
# code, the user/session ids when known, the request id (X-Request-ID) and the client address --
# never the token. Before this a refused refresh left no application log at all, so "why did this
# browser get logged out" could not be answered. Response status/detail are unchanged.
_refresh_log=logging.getLogger("flowgate.auth.refresh")
def _client_host(request):
    client=request.client
    return (client.host if client else None) or "-"
def _refresh_reject(request,reason,detail,uid=None,sid=None):
    _refresh_log.warning("auth.refresh rejected reason=%s user_id=%s session_id=%s request_id=%s client=%s",
        reason,uid or "-",sid or "-",current_request_id() or "-",_client_host(request))
    return HTTPException(401,detail)
@router.post("/refresh")
def refresh(request:Request,body:RefreshRequest):
    try:payload=decode_token(body.refresh_token)
    except jwt.ExpiredSignatureError:raise _refresh_reject(request,"token_expired","Token has expired")
    except jwt.InvalidTokenError:raise _refresh_reject(request,"token_invalid","Invalid authentication credentials")
    if payload.get("type")!="refresh" or not payload.get("jti") or not payload.get("sub"):raise _refresh_reject(request,"token_not_refresh","Invalid authentication credentials",payload.get("sub"),payload.get("sid"))
    jti,uid=payload["jti"],payload["sub"]; row=get_refresh_token(jti)
    if not row:raise _refresh_reject(request,"token_unknown","Invalid authentication credentials",uid,payload.get("sid"))
    if row.get("revoked_at"):
        sid=row.get("session_id"); session=get_session(sid) if sid else None
        if sid and session and session.get("revoked_at") and not row.get("replaced_by"):raise _refresh_reject(request,"session_revoked","session_revoked",uid,sid)
        revoke_all_sessions(uid,"reuse_detected"); raise _refresh_reject(request,"reuse_detected","Token reuse detected. All sessions revoked.",uid,sid)
    expires=datetime.fromisoformat(row["expires_at"])
    if expires.tzinfo is None:expires=expires.replace(tzinfo=timezone.utc)
    if _now_utc()>expires:revoke_refresh_token(jti); raise _refresh_reject(request,"token_expired","Token has expired",uid,row.get("session_id"))
    user=db_users.get_by_id(uid)
    if not user or not user.get("is_active"):raise _refresh_reject(request,"user_inactive","Invalid authentication credentials",uid,row.get("session_id"))
    sid=row.get("session_id")
    if sid:
        session=get_session(sid)
        if not session or session.get("revoked_at"):raise _refresh_reject(request,"session_revoked","session_revoked",uid,sid)
        # Automatic logout: the background token refresh is not activity, so it
        # neither extends last_used_at (API requests do, see middleware) nor survives idleness.
        if _session_idle(session):revoke_session(sid,uid,"admin"); raise _refresh_reject(request,"session_idle","session_idle",uid,sid)
    else:sid=create_session(uid); touch_session(sid)
    access,_=create_access_token(uid,user["username"],_roles(uid),bool(user.get("is_admin")),sid=sid)
    refresh_token,new_jti,_=create_refresh_token(uid,expires,sid); rotate_refresh_token(jti,new_jti,uid,expires,sid)
    return {"access_token":access,"refresh_token":refresh_token,"token_type":"bearer"}
def _session_idle(session):
    last=session.get("last_used_at") or session.get("created_at")
    try:
        at=datetime.fromisoformat(str(last).replace(" ","T"))
    except (TypeError,ValueError):return False
    if at.tzinfo is None:at=at.replace(tzinfo=timezone.utc)
    return (_now_utc()-at).total_seconds()>_security.idle_seconds()
@router.post("/logout")
def logout(request:Request,body:LogoutRequest,payload:dict=Depends(verify_token_allowing_password_change)):
    uid=payload.get("sub"); sid=payload.get("sid")
    if payload.get("jti") and uid:blacklist_token(payload["jti"],uid,payload.get("exp",0))
    if body.refresh_token:
        try:
            ref=decode_token_no_verify_exp(body.refresh_token); sid=ref.get("sid") or sid
            if ref.get("jti"):revoke_refresh_token(ref["jti"])
        except Exception:pass
    if sid and uid:revoke_session(sid,uid,"logout")
    return {"message":"Logged out successfully"}
@router.post("/password/change")
def password_change(request:Request,body:PasswordChangeRequest,current_user:dict=Depends(get_current_user_allowing_password_change),payload:dict=Depends(verify_token_allowing_password_change)):
    uid=current_user["user_id"]
    if current_user.get("auth_source") == "os":raise HTTPException(409,"os_user_no_password")
    if not current_user.get("first_login_required"):
        if not body.current_password:raise HTTPException(400,"current_password_required")
        if not verify_password(body.current_password,current_user.get("password","")):raise HTTPException(401,"current_password_incorrect")
    if verify_password(body.new_password,current_user.get("password","")):raise HTTPException(422,"same_as_current")
    violations=validate_password(body.new_password)
    if violations:raise HTTPException(400,{"code":"invalid_password_policy","violations":violations})
    db_users.update(uid,{"password":hash_password(body.new_password),"first_login_required":0})
    if payload.get("sid"):revoke_other_sessions(uid,payload["sid"],"password_change")
    else:revoke_all_sessions(uid,"password_change")
    return {"message":"Password changed successfully","first_login_required":False}
@router.get("/sessions")
def sessions(payload:dict=Depends(verify_token)):
    sid=payload.get("sid"); rows=list_active_sessions(payload["sub"])
    return {"sessions":[{**row,"is_current":bool(sid and row["session_id"]==sid)} for row in rows]}
@router.delete("/sessions/{session_id}")
def delete_session(session_id:str,payload:dict=Depends(verify_token)):
    if session_id==payload.get("sid"):raise HTTPException(409,"current_session_use_logout")
    if not revoke_session(session_id,payload["sub"],"remote"):raise HTTPException(404,"session_not_found")
    return {"message":"Session revoked","session_id":session_id}
@router.post("/sessions/revoke-others")
def revoke_others(payload:dict=Depends(verify_token)):
    if not payload.get("sid"):raise HTTPException(409,"current_session_unknown")
    count=revoke_other_sessions(payload["sub"],payload["sid"],"revoke_others")
    return {"message":"Other sessions revoked","revoked_count":count}
@router.get("/connection-check")
def connection_check(current_user:dict=Depends(get_current_user)):
    # Auth lookups may be cached: always reach the DB before announcing recovery.
    from flowgate.infra.db.connection import get_store
    from flowgate.infra.db.resilience import auth_unavailable
    from fastapi.responses import JSONResponse
    try:
        get_store()._fetch_one("SELECT 1 AS ok")
    except Exception as exc:
        raise auth_unavailable(exc) from exc
    return JSONResponse({"ok":True},headers={"Cache-Control":"no-store"})

@router.get("/me")
def me(current_user:dict=Depends(get_current_user_allowing_password_change)):
    from flowgate.account.identity.rbac import capabilities

    access = capabilities.memberships(current_user["user_id"])
    if current_user.get("is_admin"):
        from flowgate.infra.db.connection import get_store
        from flowgate.account.identity.rbac.access import SYSTEM_PROJECT

        # Administrators can access every real project without a membership.
        # Keep the existing project/role/sources/grants shape consumed by MyAccessSection.
        access["projects"] = [
            {"project_id": row["project_id"], "role": "role_admin",
             "sources": ["system_admin"], "grants": {"system_admin": "role_admin"}}
            for row in get_store()._fetch_all(
                sa.select(tables.projects.c.project_id).where(tables.projects.c.project_id != SYSTEM_PROJECT)
                .order_by(tables.projects.c.project_id))
        ]
    return {**access, "capabilities": capabilities.system(current_user), "user_id":current_user["user_id"],"username":current_user.get("username"),"email":_public_email(current_user),"auth_source":current_user.get("auth_source","local"),"is_admin":bool(current_user.get("is_admin")),"first_login_required":bool(current_user.get("first_login_required")),"roles":_roles(current_user["user_id"])}

# Backward-compatible helper names used by the established authentication tests.
def _check_totp_lock(user): return _lock(user,"totp")
def _increment_totp_fail(user): return _failed(user,"totp")
def _reset_totp_lock(user_id): return _reset(user_id,"totp")
def _check_login_lock(user): return _lock(user,"login")
def _increment_login_fail(user): return _failed(user,"login")
def _reset_login_lock(user_id): return _reset(user_id,"login")
