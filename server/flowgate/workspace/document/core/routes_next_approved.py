"""Approved next-step document creation and WorkPlan instruction materialization for the documents router.

Moved out of ``routes.py`` unchanged; ``routes.py`` re-exports every name.
"""
from __future__ import annotations

from flowgate.workspace.document.core.routes_common import document_write_ports
import json as _json
import re as _re
from typing import Any, Optional
from fastapi import HTTPException
from flowgate.workspace.document.core import service as document_service
from flowgate.workspace.document.core.type_code import doc_code_seq_text
from flowgate.workspace.document.core.constants import (
    INSTRUCTION_AUTO_TYPES,
    WORK_PLAN_TYPE,
)
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.infra.storage import paths as storage_paths

from flowgate.workspace.document.core.routes_common import (
    _get_project_branch, _try_close_parent_on_child_created, _document_file_path, _log,
)
from flowgate.workspace.document.core.routes_create_support import (
    _next_workflow_type, _build_next_empty_content, _auto_approved_title, _auto_approved_body,
)


class NextApprovedError(Exception):
    """Raised by :func:`create_next_approved_core`, carrying the HTTP status the caller

    should surface. The HTTP router translates it to an ``HTTPException`` (preserving the
    original 0048 status codes); the continuous-chain caller (workflow_decision_service)
    translates it to a plain error so the unmanned run pauses honestly instead of 500ing.
    """

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


# a WorkPlan N/T step carries its instruction document as the step's
# pre-instruction -- the attached Markdown file and/or the directly written text.  Both the
# automatic AI-invoke path (advance_workflow -> _auto_complete_instruction_heads) and the
# manual [승인 문서 생성] path expand exactly that document into the canonical N/T body.
#
# (historical final contract, rej_01M3AVQVHD6PSTBE): steps.note was
# NEVER a body source, because copying it produced a self-referential document (0611
# "a work order that says: write a work order"). A WorkPlan N/T step with no
# instruction document had nothing to expand and stayed the authoring hop --
# manual [승인지시서 생성] answered 409 instead of inventing a body.
#
# (explicit human override, NOT a regression fix): the user re-confirmed the
# risk and asked for a new source priority --
#   instruction file/pre_instruction_text > steps[].note > legacy generated instruction
# -- so a WorkPlan step with no instruction document now falls back to its note, and only
# falls back further to the legacy generated instruction when both are absent. When an
# instruction document IS present, the note is never merged into its body (file/text wins
# alone). This changes manual and auto_approved; ai_direct is unaffected (§6).
WORK_PLAN_INSTRUCTION_CONTENT_SOURCE = "work_plan_instruction_document"
WORK_PLAN_STEP_NOTE_CONTENT_SOURCE = "work_plan_step_note"
WORK_PLAN_LEGACY_CONTENT_SOURCE = "work_plan_legacy_generated"
# the composition rule lives in one place, shared with the v0.2 work plan deploy.
from flowgate.flow.workplan.plan.instruction_text import (  # noqa: E402
    EXTRA_HEADING as _WORK_PLAN_INSTRUCTION_EXTRA_HEADING,
    LEADING_FRONTMATTER_RE as _LEADING_FRONTMATTER_RE,
    instruction_body as _shared_instruction_body,
    instruction_document as _shared_instruction_document,
)


def _work_plan_instruction_document(head: dict) -> Optional[dict]:
    """Resolve the instruction document a WorkPlan N/T row carries, or ``None``.

    The attachment reference is validated through the same fail-closed resolver the worker
    hop uses (0554 T0014 §5) and then read from the attachment jail; a broken reference is a
    409 rather than a silently shorter instruction.
    """
    from flowgate.flow.workplan.plan import attachment as _wpa

    try:
        pre = _wpa.resolve_pre_instruction(head)
        if not pre:
            return None
        attachment = pre.get("attachment")
        attachment_text = _wpa.read_reference_text(attachment) if attachment else None
    except _wpa.PreInstructionAttachmentError as exc:
        raise NextApprovedError(409, f"WorkPlan instruction file is not readable: {exc.code}") from exc
    return _shared_instruction_document(pre.get("text"), attachment, attachment_text)


def _work_plan_instruction_body(title: str, document: dict, locale: str) -> str:
    """Compose the canonical Markdown: the instruction file first, then the written text."""
    return _shared_instruction_body(title, document, locale)


def _work_plan_step_note(head: dict) -> Optional[str]:
    """Return a WorkPlan step's one-line note, normalized, or ``None`` when blank.

    0614 T0004 human override: when a WorkPlan step carries no instruction document
    (neither pre_instruction_text nor an attached file), this note becomes the canonical
    N/T body source instead of leaving the step as an authoring hop -- the 0611 B0001
    self-referential-document risk (rej_01M3AVQVHD6PSTBE) is accepted here as a deliberate,
    superseding human decision, not reintroduced by accident. When an instruction document
    IS present, this function's result is never consulted (file/text wins alone).
    """
    from flowgate.flow.workplan.plan.sequence import normalize_note

    if not head:
        return None
    return normalize_note(head.get("note")) or None


def _work_plan_step_note_body(title: str, note: str) -> str:
    """Compose the canonical Markdown body from a WorkPlan step's one-line note.

    0611 B0001 rejected copying this exact note into a T/N body because it produced a
    self-referential document ("a work order that says: write a work order"). 0614 T0004
    explicitly re-allows it as the fallback source when the step has no instruction
    document -- see rej_01M3AVQVHD6PSTBE for why this was once forbidden.
    """
    body = note.strip()
    if not body.lstrip().startswith("#"):
        body = f"# {title}\n\n{body}"
    return body.rstrip() + "\n"


def _work_plan_instruction_descriptor(sequence_id: int, head: dict) -> Optional[dict]:
    """Return the durable WP instruction snapshot for ``head``, or ``None`` for legacy N/T.

    Raises ``NextApprovedError(409)`` when ``head`` records a card whose key cannot be
    resolved (NR0003 O6): no descriptor is better than one naming another card.

    The sequence already stores the WorkPlan document/revision identity independently from
    execution metadata.  The step key is reconstructed from that revision's same-type slot
    order; WorkPlan keys are canonical ``<type>#<ordinal>`` values.  No live WorkPlan body is
    read, so a later WP edit cannot change the approved logical-step identity.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq

    type_code = str(head.get("type") or "").upper()
    source_doc_id = str(head.get("source_doc_id") or "").strip()
    try:
        source_revision_no = int(head.get("source_revision_no"))
    except (TypeError, ValueError):
        return None
    if type_code not in INSTRUCTION_AUTO_TYPES or not source_doc_id:
        return None
    source_doc = document_service.get_document(source_doc_id)
    if source_doc is None or str(source_doc.get("type_code") or "").upper() != WORK_PLAN_TYPE:
        return None

    # a row that records its card takes the key that card had in
    # the revision the row was poured from. Counting same-type rows of one revision (below)
    # is only for rows poured before card ids existed (card id NULL): for a row with a card
    # it could name another card's key, so a key that cannot be read from the snapshot (or
    # from a retired row's own marker) refuses the materialization instead.
    card_id = head.get("source_wp_card_id")
    if card_id:
        from flowgate.flow.workplan.plan import card_identity as _cards

        if _cards.is_retired_value(card_id):
            card_key = _cards.retired_marker_key(card_id, source_revision_no)
        else:
            try:
                card_key = _cards.step_key_for_card(source_doc, source_revision_no, card_id, type_code)
            except Exception:  # noqa: BLE001 — an unreadable snapshot is a missing key
                _log.warning(
                    "work plan card key lookup failed: wp=%s rev=%s card=%s",
                    source_doc_id, source_revision_no, card_id, exc_info=True,
                )
                card_key = None
        if not card_key or not card_key.startswith(type_code + "#"):
            raise NextApprovedError(
                409,
                f"WorkPlan step key for card {card_id} cannot be resolved "
                f"in {source_doc_id} revision {source_revision_no}.",
            )
        return {
            "source_wp_doc_id": source_doc_id,
            "source_wp_revision_no": source_revision_no,
            "source_wp_step_key": card_key,
            "idempotency_key": f"{source_doc_id}:{source_revision_no}:{card_key}",
        }

    same_type = []
    for item in _db_wfseq.get_sequence_items(sequence_id) or []:
        try:
            item_revision_no = int(item.get("source_revision_no"))
        except (TypeError, ValueError):
            continue
        if (
            str(item.get("type") or "").upper() == type_code
            and str(item.get("source_doc_id") or "") == source_doc_id
            and item_revision_no == source_revision_no
        ):
            same_type.append(item)
    head_id = head.get("id")
    head_seq = head.get("item_seq")
    ordinal = next(
        (
            index for index, item in enumerate(same_type, start=1)
            if (head_id is not None and item.get("id") == head_id)
            or (head_id is None and item.get("item_seq") == head_seq)
        ),
        None,
    )
    if ordinal is None:
        return None
    step_key = f"{type_code}#{ordinal}"
    return {
        "source_wp_doc_id": source_doc_id,
        "source_wp_revision_no": source_revision_no,
        "source_wp_step_key": step_key,
        "idempotency_key": f"{source_doc_id}:{source_revision_no}:{step_key}",
    }


def _build_work_plan_instruction_content(
    *,
    project_id: str,
    module: str,
    group_id: str,
    type_code: str,
    doc_code: str,
    title: str,
    target_id: str,
    next_type: str,
    materialization: dict,
    content_source: str,
    body: str,
    attachment: Optional[dict] = None,
) -> str:
    """Build the canonical N/T: WP provenance header + an already-resolved body.

    ``content_source`` and ``body`` are resolved by the caller from the 0614 T0004 source
    priority (instruction file/pre_instruction_text > steps[].note > legacy generated
    instruction) -- this function only stitches the provenance header on top so every
    WorkPlan-materialized document (whichever source won) carries the same idempotency
    marker and can be recognized on re-entry (_materialized_document_matches).
    """
    header = _build_next_empty_content(
        project_id=project_id,
        module=module,
        group_id=group_id,
        type_code=type_code,
        doc_code=doc_code,
        title=title,
        target_id=target_id,
        next_type=next_type,
    )
    close_at = header.rfind("---\n")
    provenance_lines = [
        f"source_wp_doc_id: {_json.dumps(materialization['source_wp_doc_id'], ensure_ascii=False)}",
        f"source_wp_revision_no: {int(materialization['source_wp_revision_no'])}",
        f"source_wp_step_key: {_json.dumps(materialization['source_wp_step_key'], ensure_ascii=False)}",
        f"materialization_key: {_json.dumps(materialization['idempotency_key'], ensure_ascii=False)}",
        f"content_source: {content_source}",
    ]
    if isinstance(attachment, dict):
        provenance_lines.append(
            "source_wp_attachment: "
            + _json.dumps(attachment, ensure_ascii=False, separators=(",", ":"))
        )
    header = header[:close_at] + "\n".join(provenance_lines) + "\n" + header[close_at:]
    return header + body


def _materialized_document_matches(doc: dict, materialization: dict) -> bool:
    """Verify an occupied slot belongs to the exact WP revision/step idempotency key."""
    try:
        content = _document_file_path(doc).read_text(encoding="utf-8")
    except (HTTPException, OSError, UnicodeError):
        return False
    marker = "materialization_key: " + _json.dumps(
        materialization["idempotency_key"], ensure_ascii=False
    )
    return marker in content


_CONTENT_SOURCE_LINE_RE = _re.compile(r"(?m)^content_source:\s*(\S+)\s*$")


def _document_content_source(doc: dict) -> Optional[str]:
    """Read the ``content_source:`` provenance line back off a materialized document."""
    try:
        content = _document_file_path(doc).read_text(encoding="utf-8")
    except (HTTPException, OSError, UnicodeError):
        return None
    match = _CONTENT_SOURCE_LINE_RE.search(content)
    return match.group(1) if match else None


def materialize_work_plan_instruction(
    *,
    project_id: str,
    group_id: str,
    module: str,
    prev_doc_id: str,
    sequence_id: int,
    head: dict,
    actor_user_id: str,
    approver_perms: set,
    locale: str = "ko",
) -> dict:
    """Materialize a WP-authored N/T, delegating legacy heads to the fixed template.

    Idempotency is the logical ``WP doc_id + revision_no + step key`` embedded in the
    canonical document.  Re-entry on an occupied slot reuses that document only when its
    marker matches; a different occupant is a conflict and is never overwritten.
    A WP result reports ``content_source``: ``WORK_PLAN_INSTRUCTION_CONTENT_SOURCE`` when
    the body is the step's instruction file/pre_instruction_text,
    ``WORK_PLAN_STEP_NOTE_CONTENT_SOURCE`` when it fell back to the step's one-line note
    (0614 T0004 override of the 0611 rej_01M3AVQVHD6PSTBE contract), or
    ``WORK_PLAN_LEGACY_CONTENT_SOURCE`` when neither was present.
    """
    materialization = _work_plan_instruction_descriptor(sequence_id, head)
    if materialization is None:
        return create_next_approved_core(
            project_id=project_id,
            group_id=group_id,
            module=module,
            prev_doc_id=prev_doc_id,
            type_code=str(head.get("type") or ""),
            actor_user_id=actor_user_id,
            approver_perms=approver_perms,
            locale=locale,
        )
    result_doc_id = head.get("result_doc_id")
    if result_doc_id:
        existing = document_service.get_document(str(result_doc_id))
        if existing is not None and _materialized_document_matches(existing, materialization):
            return {
                "data": existing,
                "doc_id": existing.get("doc_id"),
                "stored_path": existing.get("file_path"),
                "materialization": materialization,
                "content_source": (
                    _document_content_source(existing) or WORK_PLAN_INSTRUCTION_CONTENT_SOURCE
                ),
                "idempotent_reuse": True,
            }
        raise NextApprovedError(409, "Workflow slot is occupied by a different document.")
    # (human rejection): review necessity is the effective review_count,
    # NOT reviewer_provider_id presence. A WorkPlan row may carry review_count > 0 with
    # reviewer_provider_id = null — "use the project default reviewer" — and
    # resolve_reviewer() already falls back to that default when no reviewer is stored.
    # Gating on reviewer_provider_id here skipped instruction review entirely for that
    # valid configuration.
    from flowgate.ai.invoke.engine import review as review_gate

    created = create_next_approved_core(
        project_id=project_id,
        group_id=group_id,
        module=module,
        prev_doc_id=prev_doc_id,
        type_code=str(head.get("type") or ""),
        actor_user_id=actor_user_id,
        approver_perms=approver_perms,
        locale=locale,
        _work_plan_materialization=materialization,
        _approve_immediately=review_gate.normalize_review_count(head.get("review_count")) == 0,
    )
    created["materialization"] = materialization
    created.setdefault("content_source", WORK_PLAN_INSTRUCTION_CONTENT_SOURCE)
    created["idempotent_reuse"] = False
    return created


def create_next_approved_core(
    *,
    project_id: str,
    group_id: str,
    module: str,
    prev_doc_id: str,
    type_code: str,
    actor_user_id: str,
    approver_perms: set,
    locale: str = "ko",
    _work_plan_materialization: Optional[dict] = None,
    _approve_immediately: bool = True,
) -> dict:
    """Create + approve an instruction document (N | T) for the current head.

    Extracted from the ``POST /next-approved`` handler (0048) so the same create-and-approve
    mechanics are reusable off the HTTP path — specifically by the unmanned continuous chain
    (group 0092 / NR0003 option B), which auto-completes instruction-series steps server-side
    instead of spending an AI worker cycle on them. Title/body are server-generated from the
    type label (P0005 §2-2 / D-B); the approve transition is enforced with ``approver_perms``
    (resolved by the caller from the SAME resolver the live approve button uses — P0005 §4,
    approve is never bypassed). Emits doc-created SSE so the auto-generated "<type> approval" appears
    in the UI without a worker-action push (NR0003 §notifications).

    Raises :class:`NextApprovedError` (status_code + detail) on every rejection so callers can
    map it to their own surface. Returns ``{"data", "doc_id", "stored_path"}`` on success.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq
    from flowgate.workspace.document.repository import documents as _db_docs
    from flowgate.infra.db.connection import get_store, now_iso
    from flowgate.workspace.document.repository.document_type_labels import get_type_name
    from flowgate.flow.workflow.pipeline.service import (
        TransitionError,
        register_workflow_result,
        transition_document_review,
    )

    type_code = (type_code or "").strip().upper()
    module = module or "none"

    #  Type whitelist — stronger than next-empty's blacklist.
    # AC is excluded naturally (AC ∉ {N,T}, the design). TS removed:
    # a test-scenario directive is token-issued (AI authors it), never auto-approved.
    if type_code not in {"N", "T", "T2"}:
        raise NextApprovedError(422, f"Auto-approved document not allowed for type: {type_code}")
    from flowgate.delivery.report.tr2 import retirement
    if retirement.is_retired_type(type_code):
        # F99-5: a new T2 instruction would open a TR2 apply proposal; TR2 is retired.
        raise NextApprovedError(retirement.http_status(),
                                f"{retirement.RETIRED_CODE}: T2 instructions are retired (TR2 is read-only)")

    # (G2) Shared guards — replicated from next-empty (documents.py next-empty path)
    # for behavior parity and next-empty regression = 0.
    prev_doc = document_service.get_document(prev_doc_id)
    if prev_doc is None:
        raise NextApprovedError(404, f"Previous document not found: {prev_doc_id}")
    if prev_doc.get("project_id") != project_id:
        raise NextApprovedError(422, "project_id does not match the previous document.")
    if prev_doc.get("group_id") != group_id:
        raise NextApprovedError(422, "group_id does not match the previous document.")

    # prev_doc may be the sequence root OR a produced child (parity with next-empty;
    # ). Resolve the owning sequence either way.
    seq = _db_wfseq.get_sequence_for_member_doc(prev_doc_id)
    if seq is None:
        raise NextApprovedError(422, "Workflow is not defined.")

    head = _db_wfseq.get_effective_head(seq["id"])
    if head is None:
        raise NextApprovedError(409, "No next workflow step exists.")
    head_type = str(head.get("type") or "").upper()
    if head_type != type_code:
        raise NextApprovedError(409, f"Current next step is {head_type}. Requested type: {type_code}")
    result_doc_id = head.get("result_doc_id")
    result_review = head.get("result_doc_review_status")
    if result_doc_id is not None and result_review != "approved":
        raise NextApprovedError(409, "Workflow step has already been created.")

    # Every creation entry point (managed /next-approved and unmanned continuation) reads
    # the same WP materialization descriptor.  The HTTP request still accepts no title or
    # content; this is an internal, provenance-gated replacement for the generic template.
    if _work_plan_materialization is None:
        _work_plan_materialization = _work_plan_instruction_descriptor(seq["id"], head)

    # (G3) Approve permission check — block with 403 BEFORE reserving a number (avoid
    # wasting a doc number). The caller resolves the real/effective permission set via the
    # same resolver as the live approve action; approve must never be bypassed with a
    # hardcoded set. A non-approver still gets 403.
    if "document.approve" not in (approver_perms or set()):
        raise NextApprovedError(403, "document.approve permission is required.")

    # (T1) The public/generic path keeps its fixed server template.  Only the private
    # WorkPlan materializer may supply a canonical instruction snapshot.
    label = get_type_name(type_code, locale)
    materialization = (
        dict(_work_plan_materialization)
        if isinstance(_work_plan_materialization, dict)
        else None
    )
    content_source: Optional[str] = None
    work_plan_body: Optional[str] = None
    work_plan_attachment: Optional[dict] = None
    if materialization is not None:
        step_key = str(materialization.get("source_wp_step_key") or "")
        if not step_key.startswith(type_code + "#"):
            raise NextApprovedError(422, "WorkPlan materialization type/step mismatch.")
        # (human override of the 0611 rej_01M3AVQVHD6PSTBE final contract):
        # instruction file/pre_instruction_text > steps[].note > legacy generated
        # instruction. the regression rejected copying the note into the body because it
        # produced a self-referential document; the note is still never merged behind an
        # instruction document -- that risk stands only when there is nothing else to use.
        instruction_document = _work_plan_instruction_document(head)
        gen_title = f"{label} — {step_key}"
        gen_body = None
        if instruction_document is not None:
            content_source = WORK_PLAN_INSTRUCTION_CONTENT_SOURCE
            work_plan_body = _work_plan_instruction_body(gen_title, instruction_document, locale)
            work_plan_attachment = instruction_document.get("attachment")
        else:
            step_note = _work_plan_step_note(head)
            if step_note:
                content_source = WORK_PLAN_STEP_NOTE_CONTENT_SOURCE
                work_plan_body = _work_plan_step_note_body(gen_title, step_note)
            else:
                content_source = WORK_PLAN_LEGACY_CONTENT_SOURCE
                work_plan_body = _auto_approved_body(label, locale)
    else:
        gen_title = _auto_approved_title(label, locale)
        gen_body = _auto_approved_body(label, locale)

    try:
        doc_code = numbering_service.reserve_document(
            group_id=group_id,
            doc_type=type_code,
            module=module,
        )
    except ValueError as exc:
        raise NextApprovedError(400, str(exc)) from exc

    numeric = doc_code_seq_text(doc_code)
    seq_no = int(numeric) if numeric is not None else 0
    doc_id = f"{group_id}.{doc_code}"
    next_type = _next_workflow_type(seq["id"], head["id"])
    doc_file_path = storage_paths.document_path(
        project_id=project_id,
        group_code=group_id,
        doc_code=doc_code,
        filename="document.md",
        module=module,
        branch=_get_project_branch(project_id),
    )
    if materialization is not None:
        md_content = _build_work_plan_instruction_content(
            project_id=project_id,
            module=module,
            group_id=group_id,
            type_code=type_code,
            doc_code=doc_code,
            title=gen_title,
            target_id=prev_doc_id,
            next_type=next_type,
            materialization=materialization,
            content_source=content_source,
            body=work_plan_body,
            attachment=work_plan_attachment,
        )
    else:
        md_content = _build_next_empty_content(
            project_id=project_id,
            module=module,
            group_id=group_id,
            type_code=type_code,
            doc_code=doc_code,
            title=gen_title,
            target_id=prev_doc_id,
            next_type=next_type,
        ) + str(gen_body) + "\n"

    try:
        doc_file_path.parent.mkdir(parents=True, exist_ok=True)
        document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.write_text(md_content, encoding="utf-8"))
    except OSError as exc:
        raise NextApprovedError(500, f"Failed to create document file: {exc}") from exc

    data: dict[str, Any] = {
        "doc_id": doc_id,
        "project_id": project_id,
        "module": module,
        "group_id": group_id,
        "type_code": type_code,
        "seq": seq_no,
        "title": gen_title,
        "status": "draft",
        "target_id": prev_doc_id,
        "triggered_by": prev_doc_id,
        "owner_id": actor_user_id,
        "file_path": storage_paths.to_storage_relative(doc_file_path, project_id),
    }

    # (TX) create → register slot → submit → approve, in a single transaction.
    # On any failure: roll back the DB and unlink the .md file (next-empty pattern).
    try:
        store = get_store()
        with store.transaction():
            doc = document_service.create_document(data, actor_user_id=actor_user_id)
            # D-C: NOT the M direct-write shortcut. Register the slot fully
            # and go through the state machine (submit → approve) so the slot meta,
            # audit log and permission check are preserved (N/T/TS are real steps).
            register_workflow_result(
                item_id=head["id"],
                registered_path=storage_paths.to_storage_relative(
                    doc_file_path, project_id
                ),
                registered_doc_id=doc["doc_id"],
                registered_at=now_iso(),
                actor_user_id=actor_user_id,
            )
            # '' → pending_review. submit is mechanical (creator == author), so the
            # hardcoded {"document.update"} is kept (mirrors next-empty).
            transition_document_review(
                doc_id=doc["doc_id"],
                action="submit",
                actor_user_id=actor_user_id,
                user_permissions={"document.update"},
                locale=locale,
            )
            # WP-materialized instructions with their own reviewer stop here. The existing
            # document review gate owns pass/reject/rework and advances only after approval.
            # Legacy instructions and reviewer-less WP instructions retain the fast path.
            if _approve_immediately:
                transition_document_review(
                    doc_id=doc["doc_id"],
                    action="approve",
                    actor_user_id=actor_user_id,
                    user_permissions=approver_perms,
                    locale=locale,
                )
            refreshed = _db_docs.get_by_id(doc["doc_id"])
            if refreshed is not None:
                doc = refreshed
    except NextApprovedError:
        try:
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.unlink(missing_ok=True))
        except OSError:
            pass
        raise
    except PermissionError as exc:
        try:
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.unlink(missing_ok=True))
        except OSError:
            pass
        raise NextApprovedError(403, str(exc)) from exc
    except TransitionError as exc:
        try:
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.unlink(missing_ok=True))
        except OSError:
            pass
        raise NextApprovedError(409, str(exc)) from exc
    except ValueError as exc:
        try:
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.unlink(missing_ok=True))
        except OSError:
            pass
        raise NextApprovedError(422, str(exc)) from exc
    except Exception:
        try:
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.unlink(missing_ok=True))
        except OSError:
            pass
        raise

    # T528: child creation → automatically transition parent (R/M) open → closed
    _try_close_parent_on_child_created(prev_doc_id, actor_user_id)

    # doc-created SSE so the auto-generated "<type> approval" instruction appears in the explorer /
    # group view without an F5. broadcast (audience="*") + threadsafe because this runs from
    # a sync worker thread (mirrors the conversation-turn publish). Best-effort: a push
    # failure must never undo the already-committed document.
    try:
        from flowgate.infra.events.publisher import (
            FlowEvent,
            broadcast_event_threadsafe,
        )
        from flowgate.infra.events.event_types import EventType

        for _evt in (
            FlowEvent(
                event_type=EventType.DOCUMENT_EXPLORER_REFRESH,
                payload={
                    "operation": "created",
                    "doc_id": doc_id,
                    "type": type_code,
                    "title": gen_title,
                    "status": doc.get("status"),
                    "revision_no": 0,
                    # this auto-generated "<type> approval" head is the
                    # auto-advance target document N0004 asked the explorer to pinpoint
                    # AND select — not merely refresh. Carry an explicit select intent so
                    # the FE can distinguish "select this" from a plain "refresh". The
                    # exact doc_id is already present (§4-3), so no extra lookup is needed;
                    # what was missing was the intent, which these two fields supply.
                    # Additive / back-compatible: a client that ignores them behaves
                    # exactly as before (a normal created refresh), and only the
                    # auto-generated next-step head carries select=True, so ordinary
                    # created/updated refreshes never make the selection "jump".
                    "select": True,
                    "focus_reason": "auto_advance",
                },
                audience="*",
                project=project_id,
                group_id=group_id,
                doc_id=doc_id,
            ),
            FlowEvent(
                event_type=EventType.GROUP_VIEW_REFRESH,
                payload={"group_id": group_id, "reason": "document_added"},
                audience="*",
                project=project_id,
                group_id=group_id,
                doc_id=doc_id,
            ),
        ):
            broadcast_event_threadsafe(_evt)
    except Exception as _sse_exc:  # pragma: no cover - defensive
        _log.warning("[next-approved] doc-created SSE publish failed (ignored): %s", _sse_exc)

    return {
        "data": doc,
        "doc_id": doc_id,
        "stored_path": str(doc_file_path),
        "content_source": content_source,
    }
