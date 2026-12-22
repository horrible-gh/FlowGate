"""The TR2 read model and the mutation state it reports: whether the stored proposal may
change right now, and why not.

Split out of ``service.py``, which imports every name here back, so
``flowgate.delivery.report.tr2.service`` still exports them. ``service`` is on an import-time
cycle: this module must not import it, and its module-level imports must not lead back
into that cycle either.
"""
from __future__ import annotations

from pathlib import Path

from flowgate.delivery.report.tr2.spec import (
    _SOURCE_HEX, Tr2ValidationError, derived_files, spec_fingerprint, target_fingerprint, target_kind,
    target_set, unavailable_files,
)
from flowgate.delivery.report.tr2.storage import SOURCE_ROOT_ERROR_CODES, resolve_source_root


def _history_state(doc: dict) -> str:
    from flowgate.delivery.report.tr2.history import source_history_state
    return source_history_state(doc["doc_id"])


def read_view(doc: dict, body: dict) -> dict:
    from flowgate.delivery.report.repository import tr_commit_ledger
    from flowgate.delivery.report.repository import tr2_approval_attempts
    from flowgate.workspace.document.core import service as document_service
    from flowgate.delivery.report.tr2.errors import TR2_ERRORS
    from flowgate.delivery.report.tr2.approval_service import retry_state
    spec = body["edit_spec"]
    baseline = body["baseline_fingerprint"]
    if not _SOURCE_HEX.fullmatch(baseline):
        raise Tr2ValidationError("tr2_history_invariant_error", "baseline_fingerprint")
    # The stored proposal loads without the source: an unregistered, missing or
    # broken group worktree leaves the source-derived facts unknown, and readiness below
    # carries the authoritative tr2_git_unavailable instead of failing the whole read.
    try:
        source_root = resolve_source_root(doc["project_id"], doc["group_id"])
    except Tr2ValidationError as exc:
        if exc.code not in SOURCE_ROOT_ERROR_CODES:
            raise
        source_root = None
    if source_root is not None and not Path(source_root).is_dir():
        source_root = None
    live = target_fingerprint(spec, source_root) if source_root is not None else None
    ledger = [row for row in tr_commit_ledger.list_by_group(doc["group_id"])
              if row.get("doc_id", row.get("tr_doc_id")) == doc["doc_id"]]
    anchors = None
    if (source_root is not None and spec.get("termination") == "ready_to_apply"
            and spec.get("edits")):
        from flowgate.delivery.report.tr2.apply_adapter import adapter
        anchors = adapter.evaluate(spec, source_root, baseline=baseline)["edits"]
    editable = document_service.is_document_editable(
        doc, final_approved=document_service.is_final_approved(doc))
    block = mutation_block(doc)
    attempts = [{**public_attempt(row),
                 "retryable": (TR2_ERRORS[row["error_code"]].retryable
                               if row.get("error_code") in TR2_ERRORS else None)}
                for row in tr2_approval_attempts.list_by_doc(doc["doc_id"])]
    from flowgate.delivery.report.tr2.precheck import readiness
    from flowgate.delivery.report.tr2.command_admission import (
        classify_gate_commands, public_admission,
    )
    gate_admission = public_admission(classify_gate_commands(
        doc["project_id"], spec.get("gate", {}).get("commands", [])))
    return {
        "document": {**doc, "editable": editable},
        "readiness": readiness(doc, body),
        "gate_admission": gate_admission,
        "mutation": {"allowed": editable and block is None,
                     "reason": block if block is not None else (None if editable else "not_editable")},
        "body": body,
        "derived": {
            "files": (derived_files(spec, source_root) if source_root is not None
                      else unavailable_files(spec)),
            "spec_fingerprint": spec_fingerprint(spec),
            "live_precheck": {"source_available": source_root is not None,
                              "baseline_fingerprint": baseline, "live_fingerprint": live,
                              "drift": baseline != live if source_root is not None else None,
                              "targets": [{"path": p, "kind": target_kind(spec, p),
                                           "exists": ((source_root / p).is_file()
                                                      if source_root is not None else None),
                                           "is_regular_file": ((source_root / p).is_file()
                                                               if source_root is not None
                                                               else None)}
                                          for p in target_set(spec)], "anchors": anchors}},
        "approval": {"latest_attempt": attempts[0] if attempts else None,
                     "attempts": attempts,
                     "retry": retry_state(doc)},
        "history": {"source_history_state": _history_state(doc), "ledger": ledger},
    }


def public_attempt(row: dict) -> dict:
    """An approval attempt as clients see it: ``error_detail`` is exception text for the log."""
    return {key: value for key, value in row.items() if key != "error_detail"}


def revert_pending(doc: dict) -> bool:
    """True while a reopened TR2's own approval commit is still live in the worktree.

    (RC3) invariant: "TR2 reopen complete" <=> "its approval commit is no
    longer live". A Time Machine reopen commits the document rewind first and cancels the
    commit afterwards (K8: git never fails a rewind), so a cancel blocked by lock
    contention leaves an editable TR2 on top of the source it already changed. A revision
    saved in that window takes its baseline from the approved source and can never apply
    again. This is the explicit intermediate state: not approved, yet a live, cancelable
    ledger row for this document. Only a successful cancel retry
    (``/return-point/cancel-commits``) clears it.
    """
    if doc.get("doc_review_status") == "approved" or not doc.get("group_id"):
        return False
    from flowgate.delivery.report.repository import tr_commit_ledger
    return bool(tr_commit_ledger.live_rows(doc["group_id"], [doc["doc_id"]]))


def group_revert_pending(group_id: str) -> list[str]:
    """The group's TR2 documents in the ``revert_pending`` state (see :func:`revert_pending`).

    (RC3): the pending state belongs to the whole group, not only to the
    TR2. While it is non-empty the workflow may not rewind further, advance, approve or
    create the next step; the cancel retry (``/return-point/cancel-commits``) is the one
    group workflow operation left open, and its success empties this list.
    """
    from flowgate.delivery.report.repository import tr_commit_ledger
    return tr_commit_ledger.revert_pending_doc_ids(group_id)


def mutation_block(doc: dict) -> str | None:
    """Why the proposal is immutable right now, or None. Approval history owns these states."""
    from flowgate.delivery.report.repository import tr2_approval_attempts
    if doc.get("doc_review_status") == "approved":
        return "approved"
    if tr2_approval_attempts.in_progress(doc["doc_id"]):
        return "applying"
    if tr2_approval_attempts.recovery_required(doc["doc_id"]):
        return "recovery_required"
    if revert_pending(doc):
        return "revert_pending"
    return None


def _assert_mutable(doc: dict) -> None:
    reason = mutation_block(doc)
    if reason == "applying":
        raise Tr2ValidationError("tr2_in_progress", "document", {"reason": reason})
    if reason == "revert_pending":
        raise Tr2ValidationError("tr2_revert_pending", "document",
                                 {"reason": "commit_cancel_blocked"})
    if reason is not None:
        raise Tr2ValidationError("tr2_spec_immutable", "document", {"reason": reason})
