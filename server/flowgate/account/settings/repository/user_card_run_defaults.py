"""User card run time defaults. Partial upserts keep the other saved fields; NULL = the system default."""
from flowgate.infra.db.connection import get_store, now_iso

TABLE = "user_card_run_defaults"
COLUMNS = ("time_limit_sec", "verify_run_sec", "ai_judge_run_sec", "code_case_timeout_sec")


def available():
    return get_store().table_exists(TABLE)


def get(user_id):
    empty = dict.fromkeys(COLUMNS)
    if not user_id or not available():
        return empty
    row = get_store()._fetch_one(f"SELECT {', '.join(COLUMNS)} FROM {TABLE} WHERE user_id = ?", [user_id])
    return {key: row[key] for key in COLUMNS} if row else empty


def patch(user_id, values):
    columns = [key for key in COLUMNS if key in values]
    if not columns:
        return
    names = ", ".join(columns)
    assignments = ", ".join(key + " = excluded." + key for key in columns)
    placeholders = ", ".join("?" for _ in columns)
    get_store()._execute(
        f"INSERT INTO {TABLE} (user_id, {names}, updated_at) VALUES (?, {placeholders}, ?) "
        f"ON CONFLICT(user_id) DO UPDATE SET {assignments}, updated_at = excluded.updated_at",
        [user_id, *(values[key] for key in columns), now_iso()],
    )
