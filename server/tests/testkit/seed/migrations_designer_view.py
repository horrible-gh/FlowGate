"""A Designer view row saved before the right-hand tab columns existed (migration 228)."""
from __future__ import annotations

from testkit.seed.migrations import Scratch
from testkit.seed.migrations_probe import insert_row

RIGHT_TABS_FILE = "228a_user_designer_view_tabs.sql"
USER_ID = "u_designer_view"
STAMP = "2026-01-01T00:00:00Z"
SAVED = {"hide_project": 0, "hide_file": 0, "hide_palette": 1, "hide_conversation": 0, "hide_git": 1,
         "start_density": "narrow"}
RIGHT_TAB_COLUMNS = ("right_tab_order", "right_tab_floating")


def seed_view_row(scratch: Scratch) -> None:
    scratch.add_user(USER_ID)
    insert_row(scratch, "user_designer_view", {"user_id": USER_ID, **SAVED, "created_at": STAMP, "updated_at": STAMP})


def view_row(scratch: Scratch) -> dict:
    """The seeded row: the columns it was saved with and the right-hand tab columns."""
    columns = (*SAVED, *RIGHT_TAB_COLUMNS)
    row = scratch.query(f"SELECT {', '.join(columns)} FROM user_designer_view WHERE user_id = ?", [USER_ID])[0]
    return {column: row[column] for column in columns}
