"""Authentication dependencies."""
import jwt
from fastapi import Depends,HTTPException,Request
from fastapi.security import OAuth2PasswordBearer
from flowgate.account.identity.auth.jwt_service import decode_token
from flowgate.infra.db.resilience import auth_unavailable
from flowgate.account.identity.auth.token_store import is_blacklisted
from flowgate.account.identity.auth.session_store import is_session_active
oauth2_scheme=OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")
class SignInExpired(HTTPException):
    """The 401 of a correctly signed token whose time ran out; the client renews it and asks again."""
    def __init__(self):super().__init__(401,"Token has expired",headers={"WWW-Authenticate":"Bearer"})
def _access_payload(token):
    credentials=HTTPException(401,"Invalid authentication credentials",headers={"WWW-Authenticate":"Bearer"})
    try:payload=decode_token(token)
    except jwt.ExpiredSignatureError:raise SignInExpired()
    except jwt.InvalidTokenError:raise credentials
    if payload.get("type")!="access":raise credentials
    if payload.get("totp_pending"):raise HTTPException(401,"2FA verification required")
    # the two checks below and get_current_user's user lookup are three independent
    # single-row lookups. With an empty cache they go three separate times, so one merged read
    # fills all three caches first. The checks themselves are unchanged, so no invalidation path moves.
    # A failure passes silently and the previous path runs as before (see auth_preamble's docstring).
    from flowgate.account.identity.auth import preamble as _preamble
    _preamble.prefetch(payload.get("jti"),payload.get("sid"),payload.get("sub"))
    try:
        if payload.get("jti") and is_blacklisted(payload["jti"]):raise HTTPException(401,"Token has been revoked")
        if payload.get("sid") and not is_session_active(payload["sid"]):raise HTTPException(401,"session_revoked")
    except HTTPException:raise
    except Exception as exc:
        raise auth_unavailable(exc) from exc
    if payload.get("sid"):_note_activity(payload["sid"],payload.get("sub"))
    return payload
# For the automatic logout security policy, an API request is session activity. It is
# stamped at most once a minute per session, and that same read signs out a session that sat
# idle longer than the policy allows (the access token alone would otherwise outlive it).
_ACTIVITY_EVERY=60.0
_activity_seen:dict={}
def _note_activity(sid,uid):
    import time
    now=time.monotonic(); last=_activity_seen.get(sid)
    if last is not None and now-last<_ACTIVITY_EVERY:return
    if len(_activity_seen)>20000:_activity_seen.clear()
    _activity_seen[sid]=now
    try:
        from flowgate.account.identity.auth.session_store import get_session,revoke_session,touch_session
        from flowgate.account.identity.auth.routes import _session_idle
        session=get_session(sid)
        if session and not session.get("revoked_at") and _session_idle(session):
            _activity_seen.pop(sid,None); revoke_session(sid,uid or session.get("user_id"),"admin")
            raise HTTPException(401,"session_idle")
        touch_session(sid)
    except HTTPException:raise
    except Exception as exc:
        _activity_seen.pop(sid,None)
        raise auth_unavailable(exc) from exc
def _cached_user(user_id):
    from flowgate.account.identity.repository import users as db_users
    from flowgate.account.identity.auth import cache as _auth_cache
    # one of the five fixed per-request auth queries.
    # db.users.create/update/delete invalidate this entry, so is_active/is_admin
    # changes take effect immediately in-process.
    try:
        return _auth_cache.user_cache().get_or_load(user_id,lambda:db_users.get_by_id(user_id))
    except Exception as exc:
        raise auth_unavailable(exc) from exc
# A user still on an issued password (first sign-in, administrator reset) may only use the routes
# that take the *_allowing_password_change dependencies: /auth/password/change, /auth/me, /auth/logout.
# The access boundary refuses the other routes before routing; the route dependency (FastAPI passes
# `request`) refuses them again. A direct call without a request only authenticates.
def verify_token(token:str=Depends(oauth2_scheme),request:Request=None):
    payload=_access_payload(token)
    user=_cached_user(payload["sub"]) if request is not None and payload.get("sub") else None
    if user and user.get("is_active") and user.get("first_login_required"):raise HTTPException(403,"password_change_required")
    if request is not None and payload.get("sub"):
        # the origin this person reached the server on, for their request-less card AI starts
        # (a remote Agent must not be handed loopback; operator_base). Never refuses the request.
        from flowgate.account.settings.system import operator_base as _operator_base
        _operator_base.remember(payload["sub"],request)
    return payload
def verify_token_allowing_password_change(token:str=Depends(oauth2_scheme)):
    return _access_payload(token)
def _session_user(payload):
    user_id=payload.get("sub")
    if not user_id:raise HTTPException(401,"Invalid token subject")
    user=_cached_user(user_id)
    if not user:raise HTTPException(401,"User not found")
    if not user.get("is_active"):raise HTTPException(401,"User account is inactive")
    return user
def get_current_user(payload:dict=Depends(verify_token)):
    return _session_user(payload)
def get_current_user_allowing_password_change(payload:dict=Depends(verify_token_allowing_password_change)):
    return _session_user(payload)
def optional_current_user(token:str|None=Depends(OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login",auto_error=False))):
    if not token:return None
    try:return get_current_user(verify_token(token))
    except HTTPException as exc:
        if exc.status_code >= 500:raise
        return None
