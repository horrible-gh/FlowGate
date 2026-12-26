"""Immutable binding of an approval/recovery request UUID to its full target."""
import hashlib
import json

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, is_unique_violation, now_iso

_b = tables.git_merge_request_binding.c


def digest(binding):
    return hashlib.sha256(json.dumps(binding, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def matches(kind, request_id, binding):
    row = get_store()._fetch_one(
        sa.select(_b.binding_digest).where(_b.kind == kind, _b.request_id == request_id))
    return None if row is None else row["binding_digest"] == digest(binding)


def bind(kind, request_id, binding):
    """True for the first insert or an identical replay; False for key reuse.

    Do not wrap a caught unique violation in a caller's transaction: PostgreSQL
    aborts that transaction. Session writers hold the domain lock, and this immutable
    insert precedes the journal write and every Git mutation.
    """
    try:
        get_store()._execute(sa.insert(tables.git_merge_request_binding).values(
            kind=kind, request_id=request_id, binding_digest=digest(binding), merge_id=binding["merge_id"],
            group_id=binding.get("group_id"), created_at=now_iso()))
        return True
    except Exception as exc:
        if not is_unique_violation(exc):
            raise
        return matches(kind, request_id, binding) is True
