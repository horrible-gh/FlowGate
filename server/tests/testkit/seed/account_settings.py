"""Stored interface settings that the settings route would refuse, written through the settings repository,
and the ``user_ui_settings`` table of the test's SQLite copy read and written with raw SQL."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

STAMP = "2026-01-01T00:00:00Z"
RETENTION = "ai_finished_card_retention_minutes"
# What the table answers when one of its own rules refuses a row.
ROW_REFUSED = sqlite3.IntegrityError


def store_right_tabs(user: dict, *, order: str, floating: str) -> None:
    """The user's Designer view row holds ``order`` and ``floating`` exactly as given, valid or not.

    ``PATCH /api/v1/me/ui-settings`` refuses a value that breaks the rule, so the row is written through the
    repository. The other columns of a new row take the values of somebody who never saved them.
    """
    from flowgate.account.settings.repository import user_designer_view
    from flowgate.account.settings.ui import service

    unset = {column: int(service.TAB_HIDDEN_DEFAULT) for column in service.TAB_HIDDEN_FIELDS.values()}
    unset[service.START_DENSITY_COLUMN] = service.START_DENSITY_DEFAULT
    user_designer_view.upsert(user["user_id"], columns={"right_tab_order": order, "right_tab_floating": floating},
                              unset_columns=unset, updated_at=STAMP)


class UiSettingsTable:
    """``user_ui_settings`` of a SQLite file on one connection of its own, foreign keys on.

    A bare user row (``user_id``) exists from the start. Rows go in as plain SQL, so the table's own rules
    answer (``ROW_REFUSED``), not the service's; nothing is committed until ``commit()``.
    """

    def __init__(self, conn: sqlite3.Connection, user_id: str):
        self.conn = conn
        self.user_id = user_id

    def add(self, **overrides) -> None:
        """One row of the user: retention 30, both times ``T`` unless given."""
        row = {"user_id": self.user_id, RETENTION: 30, "created_at": "T", "updated_at": "T", **overrides}
        self.conn.execute(
            f"INSERT INTO user_ui_settings (user_id, {RETENTION}, created_at, updated_at) VALUES (?, ?, ?, ?)",
            [row["user_id"], row[RETENTION], row["created_at"], row["updated_at"]])

    def save_again(self, retention: int, stamp: str) -> None:
        """The user's row saved once more, as the repository's upsert words it."""
        self.conn.execute(
            f"INSERT INTO user_ui_settings (user_id, {RETENTION}, created_at, updated_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT (user_id) DO UPDATE SET "
            f"{RETENTION} = excluded.{RETENTION}, updated_at = excluded.updated_at",
            [self.user_id, retention, stamp, stamp])

    def columns(self, table: str = "user_ui_settings") -> list[dict]:
        """``PRAGMA table_info`` of ``table``: one dict per column (name, notnull, dflt_value, pk, ...)."""
        return [dict(row) for row in self.conn.execute(f"PRAGMA table_info({table})").fetchall()]

    def row(self) -> "dict | None":
        found = self.conn.execute("SELECT * FROM user_ui_settings WHERE user_id = ?", [self.user_id]).fetchone()
        return dict(found) if found is not None else None

    def count(self) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) AS n FROM user_ui_settings WHERE user_id = ?", [self.user_id]).fetchone()["n"]

    def delete_user(self) -> None:
        self.conn.execute("DELETE FROM users WHERE user_id = ?", [self.user_id])

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()


@contextmanager
def ui_settings_table(path: Path, user_id: str = "usr_ui_settings"):
    """A ``UiSettingsTable`` on the SQLite file ``path`` with the bare user ``user_id`` committed; closed on exit."""
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            "INSERT OR IGNORE INTO users(user_id,username,email,password,is_active,is_admin,"
            "first_login_required,created_at,updated_at) VALUES "
            "(?,?,?,'pw',1,0,0,datetime('now'),datetime('now'))",
            [user_id, user_id, f"{user_id}@test"])
        conn.commit()
        yield UiSettingsTable(conn, user_id)
    finally:
        conn.close()
