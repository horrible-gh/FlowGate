"""TR2 retirement (F99-5, requirement §7).

v0.2 no longer runs work through a TR2 apply proposal (instruction → proposal → approval).
New work never enters TR2; a TR2 document made earlier stays readable only.

The read side (GET routes, file projection, attempts, recovery view, raw download) is
untouched. Every write side refuses with ``tr2_retired`` at one of these choke points:

- ``dedicated_windows.Tr2Save.precheck``: every canonical TR2 write (create, save, item
  mutation, reset, restore, new proposal) from the human window, the AI inbox and the API.
- ``routes._writable_doc``: the TR2 HTTP mutation routes, before any group admission.
- ``approval_service.approve``: a new apply attempt. Replays, stale-attempt recovery and an
  already applied revision are still answered so an interrupted apply is cleaned up.
- ``own_effects._tr2``: a card completion whose result is a TR2 still enters ``approve`` (so an
  interrupted attempt is rolled back there) and its ``tr2_retired`` refusal is returned as a refused
  effect (``EffectRefused("tr2_retired")``) instead of applying the proposal.
- the auto-approved next-document routes refuse a new ``T2`` instruction.
- the general document routes (``core/routes.py``): create refuses a ``T2``/``TR2``; field update
  (PATCH and its RPC alias) and state transition refuse an existing ``TR2``.
- ``core/service.delete_document``: an existing ``TR2`` is never deleted (REST, RPC alias, card
  line disposal), so its data is kept.
- the work plan: a write (create / save / inbox) refuses a positive ``T2`` count
  (``type_retired``), and applying a stored plan that still holds ``T2`` cards is refused.

Code and stored data (documents, attempts, ledger rows) are kept; only the entry is closed.
"""
from __future__ import annotations

RETIRED_CODE = "tr2_retired"
# The instruction type whose result is a TR2; new ones are not created either.
RETIRED_INSTRUCTION_TYPE = "T2"
RETIRED_REPORT_TYPE = "TR2"


def is_retired() -> bool:
    return True


def refuse(loc: str) -> None:
    """Raise the TR2 refusal for a write entry point named by ``loc``."""
    from flowgate.delivery.report.tr2.service import Tr2ValidationError
    raise Tr2ValidationError(RETIRED_CODE, loc)


def payload(loc: str) -> dict:
    """The public error body of the refusal (``code``, ``message``, ``details.loc``)."""
    from flowgate.delivery.report.tr2.errors import error_payload
    return error_payload(RETIRED_CODE, details={"loc": loc})


def http_status() -> int:
    from flowgate.delivery.report.tr2.errors import TR2_ERRORS
    return TR2_ERRORS[RETIRED_CODE].http_status


def is_retired_report(doc) -> bool:
    """An existing document is a TR2 (read-only once retired)."""
    code = str((doc or {}).get("type_code") or "").strip().upper()
    return is_retired() and code == RETIRED_REPORT_TYPE


def http_exception(loc: str):
    """The refusal as an HTTP error (410, ``detail`` = the public error body)."""
    from fastapi import HTTPException
    return HTTPException(status_code=http_status(), detail=payload(loc))


def is_retired_type(type_code) -> bool:
    """A new document of this type would enter TR2 (a T2 instruction or a TR2 proposal)."""
    code = str(type_code or "").strip().upper()
    return is_retired() and code in {RETIRED_INSTRUCTION_TYPE, RETIRED_REPORT_TYPE}
