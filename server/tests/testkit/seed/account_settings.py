"""Stored interface settings that the settings route would refuse, written through the settings repository."""
from __future__ import annotations

STAMP = "2026-01-01T00:00:00Z"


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
