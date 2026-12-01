"""Signed sessions for source filesystem regression fixtures."""
from flowgate.account.identity.auth import cache as auth_cache, jwt_service
from flowgate.infra.db import connection
from flowgate.account.identity.rbac import permission as permission_service
from sqloader.sqlite3 import SQLiteWrapper


def source_session(monkeypatch, migrated_sqlite_db):
    store = object.__new__(connection.FlowGateStore)
    store._db = SQLiteWrapper(migrated_sqlite_db("source_session.db"))
    store._sq = None
    monkeypatch.setattr(connection, "STORE", store)
    auth_cache.invalidate_everything()
    permission_service.clear_all_cache()
    import fg_harness_write_gate
    fg_harness_write_gate.install(monkeypatch)
    now = connection.now_iso()
    store._execute("INSERT INTO users(user_id,username,email,password,is_active,is_admin,created_at,updated_at) VALUES('source-admin','source-admin','source@example.test','unused',1,1,?,?)", [now,now])
    for pid in ("flowgate", "proj-t509", "p1", "other-project"):
        store._execute("INSERT INTO projects(project_id,project_name,is_active,created_at,updated_at) VALUES(?,?,1,?,?)", [pid,pid,now,now])
    raw = jwt_service.create_access_token("source-admin", "source-admin", [])[0]
    return {"Authorization": "Bearer " + raw}
