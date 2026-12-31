"""Move the message images, audio and texts, attachment requests and commit reflections of every storage root from
``work/_*`` to ``records/`` (CLI wrapper). Run it by hand, after checking that the storage and the DB are backed up.

The real logic is in server/flowgate/infra/storage/records_migration.py.

Examples (from server/, with the settings the server starts with):
    python _tools/records_migrate.py                  # counts, sizes and problems only; changes nothing
    python _tools/records_migrate.py --apply          # copy, compare, point the DB at the copies; keeps old files
    python _tools/records_migrate.py --delete-old     # remove old files that are copied and no longer named

A server that was started before this code was installed cannot read ``records/``: while one is alive, ``--apply`` is
refused. A server started afterwards may keep running during ``--apply``. ``--delete-old`` is refused while any server
is alive: one that has chosen an old path may not have opened it yet.

Exit codes: 0 = no problem, 1 = at least one item failed or was left, 2 = refused, nothing was done.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
# Add server/ to sys.path to enable importing modules.*
sys.path.insert(0, SERVER_DIR)

# The files through which a server reads and removes records in both places.
_RECORD_READERS = (
    "flowgate/infra/storage/records.py",
    "flowgate/workspace/conversation/media/image.py",
    "flowgate/workspace/conversation/media/audio.py",
    "flowgate/workspace/conversation/media/text.py",
    "flowgate/workspace/document/attachments/requests/staging.py",
    "flowgate/workspace/document/attachments/requests/retention.py",
    "flowgate/delivery/report/reflection/store.py",
)


def _print(obj: dict) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def connect() -> None:
    """Open the server's database as ``stg.py`` would find it, without ``config``: importing that migrates."""
    from dotenv import load_dotenv

    load_dotenv(os.path.join(SERVER_DIR, ".env"))
    import startup_env

    startup_env.apply()
    os.chdir(SERVER_DIR)
    from db_migration import target as db_target

    target = db_target.resolve(os.environ, SERVER_DIR)
    if target.kind == db_target.SQLITE and not os.path.isfile(target.path):
        raise SystemExit(f"DB file not found: {target.path}")
    from flowgate.infra.db import connection, sqlalchemy_db

    database = sqlalchemy_db.open_database(
        target.kind, path=target.path, host=target.host, port=target.port, user=target.user,
        password=target.password, database=target.database)
    store = connection.FlowGateStore.__new__(connection.FlowGateStore)
    store._db = database
    connection.STORE = store
    print(f"[records_migrate] database: {target.describe()}", file=sys.stderr)


def living_servers() -> list[dict]:
    """The server instances that are alive now."""
    from flowgate.delivery.gate.repository import git_concurrency
    from flowgate.infra.git.locks import instance_registry

    return [{key: row[key] for key in ("instance_id", "node_key", "pid", "started_at")}
            for row in git_concurrency.list_alive_instances()
            if instance_registry.instance_state(row["instance_id"]) == instance_registry.ALIVE]


def older_servers(servers: list[dict]) -> list[dict]:
    """Those of ``servers`` that started before the code reading ``records/`` was installed."""
    installed = 0.0
    for name in _RECORD_READERS:
        info = os.stat(os.path.join(SERVER_DIR, name))
        installed = max(installed, info.st_mtime, info.st_ctime)
    return [server for server in servers if datetime.fromisoformat(server["started_at"]).timestamp() < installed]


def run(argv: list[str]) -> int:
    """The command itself, on the database that is already open."""
    p = argparse.ArgumentParser(description="FlowGate records migration (work/_* -> records/)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="copy, compare, then update the DB paths")
    mode.add_argument("--delete-old", dest="delete_old", action="store_true",
                      help="remove old files that are copied and that no DB path names")
    args = p.parse_args(argv)

    from flowgate.infra.storage import records_migration as migration

    living = living_servers()
    older = older_servers(living)
    report = migration.new_report()
    if not (args.apply or args.delete_old):
        migration.preview(report)
        if older:
            report["notices"].append({"item": older, "reason": "restart_these_servers_before_apply"})
        if living:
            report["notices"].append({"item": living, "reason": "stop_these_servers_before_delete_old"})
    elif args.delete_old and living:
        _print({"ok": False, "refused": "a server is running; stop every server, run --delete-old, then start them",
                "servers": living})
        return 2
    elif older:
        _print({"ok": False, "refused": "a server started before this code was installed is still alive; "
                                        "restart it, then run again", "servers": older})
        return 2
    else:
        try:
            with migration.exclusive():
                (migration.apply if args.apply else migration.delete_old)(report)
        except migration.Busy as busy:
            _print({"ok": False, "refused": str(busy)})
            return 2
    ok = not report["problems"]
    _print({"ok": ok, "mode": "apply" if args.apply else "delete-old" if args.delete_old else "preview", **report})
    return 0 if ok else 1


def main(argv: list[str]) -> int:
    if "-h" not in argv and "--help" not in argv:
        connect()
    return run(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
