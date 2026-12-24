"""User card run time, count and review exhaustion defaults. Partial upserts keep the other saved fields; NULL = the
system default."""
import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_d = tables.user_card_run_defaults.c
TABLE = "user_card_run_defaults"
TIME_COLUMNS = ("time_limit_sec", "verify_run_sec", "ai_judge_run_sec", "code_case_timeout_sec")
# migration 237; review_count 238; review_count_test 246 (a new test card's review count)
COUNT_COLUMNS = ("verify_max_runs", "restart", "review_count", "review_count_test")
# migration 242: what follows an exhausted review count on a new work / test card ('continue' | 'stop')
CHOICE_COLUMNS = ("after_review_exhausted_run", "after_review_exhausted_test")
COLUMNS = TIME_COLUMNS + COUNT_COLUMNS + CHOICE_COLUMNS


def available():
    return get_store().table_exists(TABLE)


def _readable():
    store = get_store()
    return TIME_COLUMNS + tuple(key for key in COUNT_COLUMNS + CHOICE_COLUMNS if store.column_exists(TABLE, key))


def get(user_id, only=COLUMNS):
    """The saved values of ``only`` (a run reads ``TIME_COLUMNS`` alone); a missing one is None."""
    empty = dict.fromkeys(only)
    if not user_id or not available():
        return empty
    columns = [key for key in (TIME_COLUMNS if set(only) <= set(TIME_COLUMNS) else _readable()) if key in only]
    if not columns:
        return empty
    row = get_store()._fetch_one(sa.select(*(_d[key] for key in columns)).where(_d.user_id == user_id))
    return {**empty, **{key: row[key] for key in columns}} if row else empty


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
