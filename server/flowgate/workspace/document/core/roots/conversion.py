"""R↔B root conversion: judgement, coordinator and file stage.

``judge_root_conversion`` is a pure read: no number reservation, no file, no DB write. Its order is its
result — type, document, root, converted root (history), same type (no-op), disposed, AI run, a Flow both engines
own, workflow decision, root superseded without a conversion (its card's document was replaced), a root of a Graph
Flow that is not its start card's document, work going on in a Graph Flow or an unanswered question on the root of any
other Flow, Graph Flow / children / succession chain (the mode), target id, target attachment rows, body state, front
matter identity, and for a succession the expected number (``peek``, never ``reserve``) and its attachment rows.

``execute_root_conversion`` is the one entry point of the route and the v0.1 contact. Inside one Flow guard
transaction (the document's own row lock for a document without a Flow) it reads the document and its
context again, judges again and follows only that judgement: the new body file is staged next to the old
one (``write_new_file``, removed again on rollback), the DB identity is rewritten with the attachment rows
moved before the old row goes, the card lines and the draft cards (in a Graph Flow: the root binding and the current
run) follow, and the old body file, the old
attachment files and the empty old room are removed only after the outermost commit. Every cleanup removes only
the file it owns (the identity taken when it was read / made) and runs under the durable lock of the guard the
next conversion of the root takes (``flow_guard.run_cleanup``), so a conversion of another server process that
starts right after the commit or the rollback never loses the body or the attachments it staged.

A root of a Graph Flow, one with child documents, or a member of a succession chain, converts by
succession — a new document of the other type (the same seq when that number is free, else one reservation
inside the guard) takes over the body copy (identity values and title only), the review state, the attachment copies,
the card lines and the draft cards or root references; the original keeps everything and only gets ``superseded_by``,
``meta.converted_to`` and ``updated_at``. A succeeded root is refused (``root_superseded``) with its live root.
``preview_root_conversion`` puts the judgement on the console document read.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import sqlalchemy as sa
from fastapi import HTTPException

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.flow.workflow.repository import workflow_sequences as db_sequences
from flowgate.infra.db import tables
from flowgate.infra.db.connection import after_commit, get_store
from flowgate.workspace.document.core import service as document_service
from flowgate.workspace.document.core.roots import front_matter_identity as identity
from flowgate.workspace.document.core.roots import live as live_root
from flowgate.workspace.document.attachments import conversion as attachment_conversion
from flowgate.workspace.document.attachments.registry import registry_list
from flowgate.workspace.document.core.roots.conversion_errors import ConversionRefused
from flowgate.infra.storage import paths as storage_paths
from flowgate.infra.storage.body import body_read_state
from flowgate.infra.storage.files import (
    file_identity, referenced_by_any_document, remove_owned_file, write_new_file,
)
from flowgate.shared.root_titles import converted_title

_log = logging.getLogger(__name__)

ROOT_TYPES = ("R", "B")
NUMBER_SWAP, SUCCESSION = "number_swap", "succession"
REFUSED, NOOP = "refused", "noop"

# The mutation principal a conversion's AI-run check judges. None (the route) is the person, as before; the
# chat root kind tool (``interaction.chat.control.kind_tools``) names its own chat run when that run holds the
# group's active AI lease, so an edit chat may convert while it runs. Set with ``conversion_principal``.
_principal: ContextVar[Optional[Any]] = ContextVar("root_conversion_principal", default=None)


@contextmanager
def conversion_principal(principal: Optional[Any]):
    """The conversion run inside judges its AI-run check against ``principal`` (None: the person)."""
    token = _principal.set(principal)
    try:
        yield
    finally:
        _principal.reset(token)

__all__ = ["ConversionRefused", "ConversionContext", "Judgement", "read_context", "judge_root_conversion",
           "execute_root_conversion", "stage_converted_file", "finish_converted_file", "succession_number_preview",
           "allocate_succession_id", "preview_root_conversion", "document_conversion_items"]


@dataclass
class ConversionContext:
    """What the judgement reads besides the document, read by the caller at judgement time."""
    doc_id: str
    disposed: Optional[Exception] = None          # the existing refusal, raised unchanged
    ai_running: Optional[Exception] = None        # the existing mutation-policy refusal
    ownership: str = "unassigned"                 # read_ownership(...).state
    ownership_refusal: Optional[dict] = None      # the v0.1 flat body for conflict
    beside_start_card: bool = False               # a Graph Flow: the root is not its start card's document
    work_going_on: Optional[str] = None           # the code of what keeps the root as it is now (work, a question)


@dataclass
class Judgement:
    kind: str                                     # REFUSED | NOOP | NUMBER_SWAP | SUCCESSION
    refusal: Optional[Exception] = None
    new_type: Optional[str] = None
    new_id: Optional[str] = None                  # a succession: the expected number (``exact`` tells)
    mode: Optional[str] = None                    # a refusal: only when its mode was already known
    children: int = 0
    chained: bool = False
    exact: bool = False                           # ``new_id`` is the number the execution takes
    code: Optional[str] = None                    # a refusal: the the plan ``refusal.code``
    extra: dict = field(default_factory=dict)     # a refusal: the items that follow ``code``


@dataclass(frozen=True)
class StagedFile:
    path_value: Optional[str]                     # the new row's file_path
    filename: Optional[str]                       # the new row's filename
    staged: Optional[Path] = None                 # the new body file (None: no body file)
    old_abs: Optional[Path] = None
    old_identity: Optional[tuple] = None          # the old body as read: the only file its cleanup removes
    title: Optional[str] = None                   # the new row's title, worked out once for the body and the row


def _code(doc_id: str) -> str:
    return doc_id.rpartition(".")[2]


def _refused(exc: Exception, code: str, *, children: int = 0, chained: bool = False, mode: Optional[str] = None,
             **extra: Any) -> Judgement:
    if mode is not None:
        extra["mode"] = mode
    return Judgement(REFUSED, refusal=exc, mode=mode, children=children, chained=chained, code=code, extra=extra)


def read_context(doc_id: str, doc: Optional[dict]) -> ConversionContext:
    """Disposed, AI run (DB lease) and Flow ownership as they are now — the existing checks, captured."""
    from flowgate.workspace.document.core import routes
    from flowgate.flow.graph.engine import v01_contact
    from flowgate.flow.graph.engine.engine_router import read_ownership

    context = ConversionContext(doc_id)
    if doc is None:
        return context
    try:
        routes._reject_if_group_disposed(doc)
    except HTTPException as exc:
        context.disposed = exc
    try:
        principal = _principal.get()
        if principal is None:
            routes._reject_if_group_ai_running(doc)
        else:
            from flowgate.workspace.document.core.mutation_policy import assert_group_mutation_allowed
            assert_group_mutation_allowed(doc.get("group_id"), principal, "document mutation")
    except Exception as exc:  # noqa: BLE001 — re-raised unchanged when the judgement reaches it
        context.ai_running = exc
    flow_id = doc.get("group_id")
    if flow_id:
        own = read_ownership(flow_id)                 # a failed read stops here, never a guessed state
        context.ownership = own.state
        if own.state == "conflict":
            context.ownership_refusal = v01_contact.ownership_refusal(own, doc.get("doc_id") or doc_id, flow_id).body()
        elif live_root.is_root_type(doc) and not live_root.is_succeeded_root(doc):
            if own.state != "graph":
                context.work_going_on = v01_contact.open_question_code(flow_id, doc["doc_id"])
            else:
                context.beside_start_card = not v01_contact.is_start_card_document(flow_id, doc["doc_id"])
                if not context.beside_start_card:
                    context.work_going_on = v01_contact.conversion_blocking_code(flow_id, doc["doc_id"])
    return context


def child_count(doc: dict) -> int:
    """The existing child-document query (any status)."""
    group_id = doc.get("group_id")
    if not group_id:
        return 0
    _d = tables.documents.c
    doc_id = doc["doc_id"]
    # A missing id matches no row; ``!= None`` would be IS NOT NULL and match every document.
    other = sa.null() if doc_id is None else _d.doc_id != doc_id
    rows = get_store()._fetch_all(
        sa.select(_d.doc_id)
        .where(_d.group_id == group_id, other, sa.or_(_d.triggered_by == doc_id, _d.target_id == doc_id))
    )
    return len(rows or [])


def _body_identity(doc: dict) -> tuple[str, Optional[identity.IdentityCheck]]:
    """(body state, identity check of the readable body). Read errors are the caller's to isolate."""
    state, _text = body_read_state(doc)
    if state != "readable":
        return state, None
    path, _located = storage_paths.locate_storage_path(
        (doc.get("file_path") or "").strip(), doc.get("project_id"), doc.get("branch") or "main")
    if path is None:
        raise FileNotFoundError(doc.get("file_path"))
    data = path.read_bytes()
    data.decode("utf-8")                              # checked only; the bytes stay as they are
    return state, identity.check(data, doc.get("type_code") or "", _code(doc["doc_id"]))


def _superseded(doc: dict, doc_id: str) -> Judgement:
    live = live_root.live_end_doc_id(doc)
    return _refused(ConversionRefused("root_superseded", doc_id=doc_id, live_root_doc_id=live), "root_superseded",
                    children=child_count(doc), chained=live_root.in_succession_chain(doc), live_root_doc_id=live)


def judge_root_conversion(doc: Optional[dict], new_type: Any, context: ConversionContext) -> Judgement:
    """Pure read, the order is the result."""
    doc_id = (doc or {}).get("doc_id") or context.doc_id
    t = str(new_type or "").strip().upper()
    if t not in ROOT_TYPES:
        return _refused(HTTPException(
            status_code=422, detail=f"Target type must be one of {sorted(ROOT_TYPES)}; got {t!r}."),
            "invalid_target_type")
    if doc is None:
        return _refused(HTTPException(status_code=404, detail=f"Document not found: {doc_id}"), "not_found")
    current = (doc.get("type_code") or "").upper()
    if current not in ROOT_TYPES:
        return _refused(HTTPException(
            status_code=422,
            detail=f"Only workflow root documents (R/B) can be converted; {doc_id} is {current}."), "not_root")
    if live_root.is_converted_root(doc):          # before the no-op: asking for its own type is refused too
        return _superseded(doc, doc_id)
    if current == t:
        return Judgement(NOOP)
    if context.disposed is not None:
        return _refused(context.disposed, "group_disposed")
    if context.ai_running is not None:
        return _refused(context.ai_running, "group_ai_running")
    if context.ownership == "conflict":
        body = context.ownership_refusal or {"error": "flow_ownership_conflict", "doc_id": doc_id}
        return _refused(ConversionRefused(body["error"], body=body), body["error"])
    if db_sequences.get_sequence_by_doc_id(doc_id) is not None:
        return _refused(HTTPException(
            status_code=409, detail="Cannot convert root type after the workflow decision was taken."),
            "decision_taken")
    if live_root.is_succeeded_root(doc):          # replaced on its card only
        return _superseded(doc, doc_id)
    if context.beside_start_card:
        return _refused(ConversionRefused("root_not_start_card", doc_id=doc_id), "root_not_start_card")
    if context.work_going_on is not None:
        return _refused(ConversionRefused(context.work_going_on, doc_id=doc_id), context.work_going_on)
    children = child_count(doc)
    chained = live_root.in_succession_chain(doc)          # The meta marks, parsed here
    # The binding, the run and the history of a Graph Flow name the old document: its row is never removed.
    mode = NUMBER_SWAP if children == 0 and not chained and context.ownership != "graph" else SUCCESSION
    seen = {"children": children, "chained": chained}
    new_id = None
    if mode == NUMBER_SWAP:
        new_id = document_service.compute_converted_doc_id(doc_id, t)
        if db_docs.get_by_id(new_id) is not None:
            return _refused(HTTPException(status_code=409, detail=f"Target doc_id already exists: {new_id}."),
                            "target_id_exists", target_doc_id=new_id, **seen)
        if registry_list(new_id):
            return _refused(ConversionRefused(
                "attachment_target_rows_exist", doc_id=doc_id, target_doc_id=new_id, mode=mode),
                "attachment_target_rows_exist", target_doc_id=new_id, mode=mode, **seen)
    try:
        state, found = _body_identity(doc)        # one read per judgement; errors stay inside this boundary
    except (OSError, UnicodeError):
        state, found = "read_error", None         # never read as "empty" or "no identity fields"
    if state == "read_error" or (mode == SUCCESSION and state != "readable"):
        # A number swap of a root without its file keeps the existing behaviour (path value only); a
        # succession copies the body, so it needs one it can read.
        return _refused(ConversionRefused("root_body_unreadable", doc_id=doc_id, reason=state, mode=mode),
                        "root_body_unreadable", reason=state, mode=mode, **seen)
    if found is not None and not found.safe:
        return _refused(ConversionRefused(
            "front_matter_identity_unsafe", doc_id=doc_id, reason=found.reason, field=found.field),
            "front_matter_identity_unsafe", reason=found.reason, field=found.field, **seen)
    if mode == NUMBER_SWAP:
        return Judgement(NUMBER_SWAP, new_type=t, new_id=new_id, mode=mode, exact=True, **seen)
    new_id, exact = succession_number_preview(doc, t)
    if exact and registry_list(new_id):
        return _refused(ConversionRefused(
            "attachment_target_rows_exist", doc_id=doc_id, target_doc_id=new_id, mode=mode),
            "attachment_target_rows_exist", target_doc_id=new_id, mode=mode, **seen)
    return Judgement(SUCCESSION, new_type=t, new_id=new_id, mode=mode, exact=exact, **seen)


# ── succession number ───────────────────────────────────────────

def _group_counter(doc: dict) -> tuple[Optional[str], Optional[int]]:
    """(project id, the group-shared document counter's ``last_seq`` or None): a SELECT only."""
    from flowgate.workspace.project.repository import groups as db_groups

    group_id = doc.get("group_id")
    group = db_groups.get_by_id(group_id) if group_id else None
    if group is None:
        return None, None
    _n = tables.id_counter.c
    row = get_store()._fetch_one(
        sa.select(_n.last_seq).where(
            _n.project_id == group["project_id"], _n.module == (doc.get("module") or "none"),
            _n.group_seq == group_id, _n.sub_group_seq == "", _n.series == "", _n.type_code == "__doc__"))
    return group["project_id"], (int(row["last_seq"]) if row and row.get("last_seq") is not None else None)


def succession_number_preview(doc: dict, new_type: str) -> tuple[str, bool]:
    """(doc_id, exact). The same seq when no document holds it; else the expected next number. Reads only:
    the shared counter's ``last_seq + 1``, or ``peek_document_code`` (MAX(seq)+1, the seed rule of a missing
    counter) — never ``reserve_document``, so ``id_counter`` stays as it is (V-B3-12)."""
    from flowgate.workspace.project.numbering import service as numbering_service
    from flowgate.workspace.project.numbering.id_formatter import format_doc_code

    candidate = document_service.compute_converted_doc_id(doc["doc_id"], new_type)
    if db_docs.get_by_id(candidate) is None:
        return candidate, True
    group_id, module = doc["group_id"], doc.get("module") or "none"
    project_id, last_seq = _group_counter(doc)
    if last_seq is None:
        return f"{group_id}.{numbering_service.peek_document_code(group_id, new_type, module=module)}", False
    width = numbering_service._get_widths(project_id)["document"]
    return f"{group_id}.{format_doc_code(new_type, last_seq + 1, width)}", False


def allocate_succession_id(doc: dict, new_type: str) -> str:
    """The coordinator's number, inside the guard: the same seq when free (no reservation; a cancelled row
    counts as taken), else the one ``reserve_document`` of this conversion — rolled back with it."""
    from flowgate.workspace.project.numbering import service as numbering_service

    candidate = document_service.compute_converted_doc_id(doc["doc_id"], new_type)
    if db_docs.get_by_id(candidate) is None:
        return candidate
    code = numbering_service.reserve_document(doc["group_id"], new_type, module=doc.get("module") or "none")
    return f"{doc['group_id']}.{code}"


# ── file stage ───────────────────────────────────────────────────

def _converted_path_string(raw: str, old_code: str, new_code: str) -> str:
    base = raw.replace("\\", "/").rsplit("/", 1)[-1]
    renamed = document_service._converted_filename(base, old_code, new_code)
    return raw[: len(raw) - len(base)] + renamed if renamed else raw


def stage_converted_file(doc: dict, new_id: str, new_type: str, mode: str) -> StagedFile:
    from flowgate.flow.graph.ports.card_document_ports import dedicated_write
    return dedicated_write("conversion_stage", doc, new_id, new_type, mode, None)[0]


def prepare_converted_file(doc: dict, new_id: str, new_type: str, mode: str):
    """Prepare the converted body next to the original, which is never touched here (both modes)."""
    doc_id = doc["doc_id"]
    old_code, new_code = _code(doc_id), _code(new_id)
    filename = document_service._converted_filename(doc.get("filename"), old_code, new_code)
    title = converted_title(doc.get("title"), (doc.get("type_code") or "").upper(), new_type)
    raw = (doc.get("file_path") or "").strip()
    if not raw:
        if mode == SUCCESSION:                                     # the body went missing after the judgement
            raise ConversionRefused("root_body_unreadable", doc_id=doc_id, reason="file_path_missing", mode=mode)
        return StagedFile(doc.get("file_path"), filename, title=title), None    # number swap: the value stays
    try:
        old_abs, state = storage_paths.locate_storage_path(raw, doc.get("project_id"), doc.get("branch") or "main")
    except (OSError, UnicodeError):
        raise ConversionRefused("root_body_unreadable", doc_id=doc_id, reason="read_error", mode=mode)
    if old_abs is None:
        if mode == SUCCESSION:                                     # the body went missing after the judgement
            raise ConversionRefused("root_body_unreadable", doc_id=doc_id, reason=state, mode=mode)
        return StagedFile(_converted_path_string(raw, old_code, new_code), filename, title=title), None
    new_name = document_service._converted_filename(old_abs.name, old_code, new_code)
    if new_name == old_abs.name:
        new_name = f"{new_code}_{old_abs.name}"                    # a name that does not start with the code
    new_abs = old_abs.parent / new_name
    old_identity = file_identity(old_abs)
    try:
        data = old_abs.read_bytes()
        data.decode("utf-8")
        data = identity.rewrite(data, doc.get("type_code") or "", old_code, new_type, new_code)
        data = identity.rewrite_title(data, doc.get("title"), title)
    except identity.IdentityUnsafe as exc:
        raise ConversionRefused("front_matter_identity_unsafe", doc_id=doc_id, reason=exc.check.reason,
                                field=exc.check.field)
    except (OSError, UnicodeError):
        raise ConversionRefused("root_body_unreadable", doc_id=doc_id, reason="read_error", mode=mode)
    if doc.get("filename") == old_abs.name:
        filename = new_abs.name
    return StagedFile(storage_paths.to_storage_relative(new_abs, doc.get("project_id")), filename,
                      new_abs, old_abs, old_identity, title), data


def _remove_old_body(old_abs: Path, old_identity: Optional[tuple]) -> None:
    """Under the durable lock: a path another row uses, or that holds another file by now, is kept."""
    try:
        if referenced_by_any_document(old_abs):
            _log.info("old body kept, still referenced: %s", old_abs)
            return
        remove_owned_file(old_abs, old_identity)
    except Exception:  # noqa: BLE001 — committed already; the old file is referenced by no row
        _log.warning("old body cleanup failed: %s", old_abs, exc_info=True)


def _run_cleanup(key, body, what: str) -> None:
    from flowgate.flow.graph.canvas.flow_guard import run_cleanup

    try:
        run_cleanup(key, body, what)
    except Exception:  # noqa: BLE001 — committed already; a file left behind is an unreferenced orphan
        _log.warning("%s failed", what, exc_info=True)


def finish_converted_file(staged: StagedFile, mode: str, doc_id: str, cleanup_key) -> None:
    """Number swap only: queue removing the old body after the outermost commit.

    ``cleanup_key`` is the guard of the document as committed — the one the next conversion takes."""
    if mode != NUMBER_SWAP or staged.staged is None:
        return
    old_abs, old_identity = staged.old_abs, staged.old_identity
    if not after_commit(lambda: _run_cleanup(cleanup_key, lambda: _remove_old_body(old_abs, old_identity),
                                             f"old body cleanup {old_abs}")):
        raise ConversionRefused("transaction_required", doc_id=doc_id)


# ── coordinator ──────────────────────────────────────────────────

def execute_root_conversion(doc_id: str, new_type: Any, actor: Optional[str]) -> dict:
    from flowgate.flow.graph.ports.card_document_ports import dedicated_write
    return dedicated_write("convert", doc_id, new_type, actor)


def _execute_in_guard(doc_id: str, new_type: Any, actor: Optional[str]) -> dict:
    doc = db_docs.get_by_id(doc_id)
    judged = judge_root_conversion(doc, new_type, read_context(doc_id, doc))
    if judged.kind == REFUSED:
        # The judgement's code (``decision_taken``, ``target_id_exists`` ...) rides along for callers that
        # answer with a code (the chat root kind tool); the route's answer does not change.
        try:
            code = judged.refusal.conversion_code
        except AttributeError:
            code = None
        if code is None:
            try:
                judged.refusal.conversion_code = judged.code
            except AttributeError:
                pass
        raise judged.refusal
    if judged.kind == NOOP:
        return {"data": doc}
    try:
        if judged.kind == SUCCESSION:
            return _convert_by_succession(doc, judged, actor)
        return _convert_by_number_swap(doc, judged, actor)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=409, detail=f"Conversion failed: {exc}") from exc


def _convert_by_number_swap(doc: dict, judged: Judgement, actor: Optional[str]) -> dict:
    """Number known (no reservation) -> target rows empty -> body staged -> attachments staged ->
    new row, references, attachment rows, old row -> card lines -> draft cards -> cleanup queued."""
    from flowgate.flow.graph.engine import v01_contact
    from flowgate.flow.graph.canvas.flow_guard import document_guard_key

    old_id, new_id, mode = doc["doc_id"], judged.new_id, judged.mode
    old_type, new_type = (doc.get("type_code") or "").upper(), judged.new_type
    attachment_conversion.require_target_empty(old_id, new_id, mode, "number_confirmed")
    from flowgate.flow.graph.ports.card_document_ports import dedicated_write
    staged, doc, pending = dedicated_write("conversion_stage", doc, new_id, new_type, mode, actor)
    stage = attachment_conversion.stage_attachment_room(doc, new_id, staged.path_value, mode)
    inserted = document_service.convert_by_number_swap(
        doc, new_id, new_type, staged.path_value, staged.filename, actor,
        before_delete=lambda: attachment_conversion.reassign_attachment_rows(doc, new_id, stage, mode),
        new_title=staged.title,
        note_suffix=(f" mode={mode} children=0 attachments={stage.reassigned_count}/0"
                     f" ghosts={stage.ghost_count}"),
    )
    draft_node_keys = v01_contact.follow_root_conversion(doc, inserted, old_type=old_type, new_type=new_type,
                                                         actor=actor)
    dedicated_write("conversion_finish", pending, inserted, bool(draft_node_keys))
    cleanup_key = document_guard_key(inserted, new_id)          # the guard the next conversion of the root takes
    finish_converted_file(staged, mode, old_id, cleanup_key)
    attachment_conversion.finish_attachment_room(stage, old_id, cleanup_key)
    _log.info("root converted mode=%s %s -> %s children=0", mode, old_id, new_id)
    return {
        "data": inserted,
        "conversion": {
            "mode": mode, "old_doc_id": old_id, "new_doc_id": new_id, "old_type": old_type, "new_type": new_type,
            "child_count": 0,
            "attachments": {"count": stage.reassigned_count, "ghosts": stage.ghost_count},
            "draft_node_keys": list(draft_node_keys),
        },
    }


def _convert_by_succession(doc: dict, judged: Judgement, actor: Optional[str]) -> dict:
    """Number (the same seq, or one reservation) -> target rows empty -> body copy staged ->
    attachments checked and copied -> new row, the original's three columns, attachment rows, events -> card
    lines -> draft cards, or a Graph Flow's root binding and current run. The original body, attachments and room
    stay; nothing of theirs is queued for cleanup."""
    from flowgate.flow.graph.engine import v01_contact

    old_id, mode, children = doc["doc_id"], SUCCESSION, judged.children
    old_type, new_type = (doc.get("type_code") or "").upper(), judged.new_type
    new_id = allocate_succession_id(doc, new_type)
    attachment_conversion.require_target_empty(old_id, new_id, mode, "number_confirmed")
    staged = stage_converted_file(doc, new_id, new_type, mode)
    stage = attachment_conversion.stage_attachment_room(doc, new_id, staged.path_value, mode)
    inserted = document_service.convert_by_succession(
        doc, new_id, new_type, staged.path_value, staged.filename, children, actor,
        after_original=lambda: attachment_conversion.copy_attachments(doc, new_id, stage, mode),
        new_title=staged.title,
    )
    draft_node_keys = v01_contact.follow_root_conversion(doc, inserted, old_type=old_type, new_type=new_type,
                                                         actor=actor)
    if judged.new_id != new_id:
        _log.info("succession number differs from the judgement: %s -> %s (judged %s)", old_id, new_id, judged.new_id)
    _log.info("root converted mode=%s %s -> %s children=%d", mode, old_id, new_id, children)
    return {
        "data": inserted,
        "conversion": {
            "mode": mode, "old_doc_id": old_id, "new_doc_id": new_id, "old_type": old_type, "new_type": new_type,
            "child_count": children,
            "attachments": {"count": stage.reassigned_count, "ghosts": stage.ghost_count},
            "draft_node_keys": list(draft_node_keys),
        },
    }


# ── console read ────────────────────────────────────────────────

def document_conversion_items(doc: dict) -> dict:
    """``converted_from`` / ``converted_to`` unfolded from ``meta``, the earlier documents of the succession chain
    (their questions and answers stay on them) and the live root of an R/B document."""
    live = None
    if live_root.is_root_type(doc):
        live = live_root.live_end_doc_id(doc) if live_root.is_succeeded_root(doc) else doc.get("doc_id")
    return {
        "converted_from": live_root.conversion_mark(doc, "converted_from"),
        "converted_to": live_root.conversion_mark(doc, "converted_to"),
        "converted_predecessors": live_root.succession_predecessors(doc),
        "live_root_doc_id": live,
    }


def preview_root_conversion(doc: dict) -> Optional[dict]:
    """The judgement for the other root type as of now (``include=root_conversion``), or None for a non-root.

    A pure read: the same ``judge_root_conversion`` the execution runs, outside its guard — so the number of
    a succession that would need a reservation is the expected one (``new_doc_exact`` false)."""
    current = (doc.get("type_code") or "").upper()
    if current not in ROOT_TYPES:
        return None
    target = "B" if current == "R" else "R"
    judged = judge_root_conversion(doc, target, read_context(doc["doc_id"], doc))
    out = {
        "target_type": target, "decision": judged.kind, "mode": judged.mode, "refusal": None,
        "new_doc_id": None, "new_doc_exact": False, "child_count": judged.children, "chained": judged.chained,
        "live_root_doc_id": None,
        "read_at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
    }
    if judged.kind == REFUSED:
        out["refusal"] = {"code": judged.code, **judged.extra}
        out["live_root_doc_id"] = judged.extra.get("live_root_doc_id") if judged.code == "root_superseded" else None
    else:
        out["new_doc_id"], out["new_doc_exact"] = judged.new_id, judged.exact
    return out
