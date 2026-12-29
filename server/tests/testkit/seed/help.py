"""Tokens of every kind for the interaction/help tests: the help a worker sees depends on the document its token is
bound to, the scope of the token and the project's source mode.

    from testkit.seed import help as help_seed
    raw = help_seed.document_token(flow, user, "TR")                 # edit token of a new TR document of the Flow
    raw = help_seed.document_token(flow, user, "P", scope="review")  # a review token of a design document
    raw = help_seed.chat_token(flow, user)                           # the token of a chat (CH) of the Flow
    help_seed.local_source(project)                                  # the project keeps its source on the user's machine
    help_seed.group_documents(flow, user, ["R", "D"])                # documents of the Flow, numbered in the order given

The builders call the server's own services; they need ``store``.
"""
from __future__ import annotations

import itertools

from testkit.seed import conversations, documents, tokens

_numbers = itertools.count(500)


def document_token(flow: dict, user: dict, type_code: str, *, scope: str = "edit", **options) -> str:
    """A new document of ``type_code`` in ``flow`` and the raw token of ``scope`` bound to it.

    ``options`` go to the token service unchanged (``continuation_locale``, ``continuation_target_seq``, ...).
    """
    document = documents.create_document(flow, user, type_code=type_code, seq=next(_numbers))
    return issue(document, user, scope=scope, **options)


def issue(document: dict, user: dict, *, scope: str = "edit", **options) -> str:
    """The raw token of ``scope`` for an existing ``document``."""
    from flowgate.account.identity.tokens import service

    return service.issue(project=document["project_id"], group_id=document.get("group_id"), action_scope=scope,
                         doc_ref=document["doc_id"], issued_to=user["user_id"], **options)["raw_token"]


def chat_token(flow: dict, user: dict, *, mode: str = "read", **options) -> str:
    """The token of a new chat (CH) of ``flow``: read-only as a chat of a user who changed nothing is, or the chat
    mode ``mode`` (``execute`` or ``edit``) the user saved for this Flow before the token was issued."""
    from flowgate.interaction.chat.runtime import settings
    from flowgate.workspace.document.repository import documents as stored

    if mode != "read":
        settings.save_chat_settings(user["user_id"], {"source_access_mode": mode},
                                    (flow["project_id"], flow["group_id"]))
    chat = conversations.create_conversation(flow, user)

    return issue(stored.get_by_id(chat["doc_id"]), user, scope="chat", **options)


def token_without_group(project: dict, document: dict, user: dict) -> str:
    """An edit token of ``project`` that names no Flow (the group lookups of help have nothing to look up)."""
    from flowgate.account.identity.tokens import service

    return service.issue(project=project["project_id"], group_id=None, action_scope="edit",
                         doc_ref=document["doc_id"], issued_to=user["user_id"])["raw_token"]


def local_source(project: dict) -> None:
    """Make the project's source access local: the server does not offer its source tools."""
    from flowgate.account.settings.system import source_mode

    source_mode.set_project_mode(project["project_id"], source_mode.MODE_LOCAL)


def group_documents(flow: dict, user: dict, types: list[str]) -> list[dict]:
    """One document per type in ``types``, numbered in that order (returned as stored)."""
    return [documents.create_document(flow, user, type_code=code, seq=next(_numbers)) for code in types]


def names_of(client, query: str = "") -> list:
    response = client.get("/api/v1/help" + query)
    if response.status_code != 200:
        raise AssertionError(response.text)
    return [item["name"] for item in response.json()["items"]]


def children_of(client, name: str) -> set:
    response = client.get(f"/api/v1/help/items/{name}")
    if response.status_code != 200:
        raise AssertionError(response.text)
    return {child["name"] for child in response.json()["children"]}
