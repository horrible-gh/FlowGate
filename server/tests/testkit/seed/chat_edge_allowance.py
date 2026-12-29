"""The allowance of a blocked answer and the call it started, as the server keeps them."""
from __future__ import annotations

from flowgate.interaction.chat.repository import chat_edge_allowances


def state(allowance_id: str) -> str:
    return chat_edge_allowances.get(allowance_id)["state"]


def run_id_of(response) -> str:
    if response.status_code != 200:
        raise AssertionError(response.text)
    return (response.json().get("run") or response.json())["run_id"]
