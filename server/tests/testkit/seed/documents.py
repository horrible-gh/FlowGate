"""Documents, created through the document service."""
from __future__ import annotations

import itertools

_numbers = itertools.count(1)


def create_document(flow: dict, owner: dict, *, type_code: str = "N", title: str | None = None,
                    status: str = "draft", seq: int | None = None, **fields) -> dict:
    """Create a document row in ``flow`` and record its ``doc_created`` workflow event.

    ``fields`` are passed to the document service unchanged (``target_id``, ``file_path``, ...).
    """
    from flowgate.workspace.document.core import service

    number = seq if seq is not None else next(_numbers)
    group_id = flow["group_id"]
    data = {
        "doc_id": f"{group_id}.{number:04d}-{type_code}",
        "project_id": flow["project_id"],
        "module": flow.get("module") or "none",
        "group_id": group_id,
        "type_code": type_code,
        "seq": number,
        "title": title or f"Document {number}",
        "status": status,
        "owner_id": owner["user_id"],
        **fields,
    }
    return service.create_document(data, actor_user_id=owner["user_id"])
