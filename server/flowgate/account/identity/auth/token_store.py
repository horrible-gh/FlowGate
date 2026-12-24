"""Access blacklist and refresh-token persistence."""
from datetime import datetime,timezone
import sqlalchemy as sa
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store,now_iso
from flowgate.account.identity.auth import cache as _auth_cache
_rt=tables.refresh_tokens.c
def _iso(dt):return dt.isoformat(timespec="seconds")
def blacklist_token(jti,user_id,exp_timestamp):
    get_store()._execute("INSERT OR IGNORE INTO token_blacklist (jti,user_id,revoked_at,expires_at) VALUES (?,?,?,?)",[jti,user_id,now_iso(),_iso(datetime.fromtimestamp(exp_timestamp,timezone.utc))])
    _auth_cache.invalidate_token(jti)  # revocation must take effect now, not in TTL seconds
def is_blacklisted(jti):
    # one of the five fixed per-request auth queries.
    return _auth_cache.blacklist_cache().get_or_load(
        jti, lambda: get_store()._fetch_one(
            sa.select(tables.token_blacklist.c.jti).where(tables.token_blacklist.c.jti==jti)) is not None)
def store_refresh_token(jti,user_id,expires_at,session_id=None):
    get_store()._execute(sa.insert(tables.refresh_tokens).values(
        jti=jti,user_id=user_id,issued_at=now_iso(),expires_at=_iso(expires_at),session_id=session_id))
def get_refresh_token(jti):return get_store()._fetch_one(sa.select(tables.refresh_tokens).where(_rt.jti==jti))
def revoke_refresh_token(jti):
    get_store()._execute(sa.update(tables.refresh_tokens).where(_rt.jti==jti).values(revoked_at=now_iso()))
def revoke_all_refresh_tokens(user_id):
    get_store()._execute(sa.update(tables.refresh_tokens).where(_rt.user_id==user_id,_rt.revoked_at.is_(None))
                         .values(revoked_at=now_iso()))
def rotate_refresh_token(old_jti,new_jti,user_id,new_expires_at,session_id=None):
    store=get_store()
    with store.transaction():
        now=now_iso()
        store._execute(sa.insert(tables.refresh_tokens).values(
            jti=new_jti,user_id=user_id,issued_at=now,expires_at=_iso(new_expires_at),session_id=session_id))
        store._execute(sa.update(tables.refresh_tokens).where(_rt.jti==old_jti).values(revoked_at=now,replaced_by=new_jti))
