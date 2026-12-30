"""Storage and registration of a new document submission (``action: new``) that passed its checks.

Split out of ``routes.py``, whose ``_handle_new`` runs both steps. Each answers the failure, or None.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.infra.db.connection import now_iso
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.workspace.project.numbering.id_formatter import parse_doc_code
from flowgate.delivery.report.tr2 import service as tr2_service
from flowgate.delivery.report.tr2.errors import TR2_ERRORS, error_payload
from flowgate.delivery.report.commit import scope as tr_scope_service
from flowgate.infra.storage.paths import to_storage_relative
from flowgate.shared import commit_style

from flowgate.workspace.document.inbox.routes_common import _build_doc_id, _fail, _resolve_storage_path
from flowgate.workspace.document.inbox.routes_body import _extract_title_from_content, _write_submission_body
from flowgate.workspace.document.inbox.routes_checks import _resolve_origin_provider_name, _tr_scope_meta
from flowgate.workspace.document.inbox.routes_new_checks import NewSubmission, db_events


def store_file(new: NewSubmission, body: dict) -> Optional[JSONResponse]:
    """Step 6: reserve the number, write the file and settle the values of the document row."""
    project = new.project
    module = new.module
    doc_type = new.doc_type
    content = new.content
    related_doc_ids = new.related_doc_ids
    title_override = new.title_override
    token_rec = new.token_rec
    group = new.group
    _probed_submission_text = new.probed_submission_text
    body_for_guards = new.body_for_guards
    tr2_body = new.tr2_body
    fingerprints = new.fingerprints
    tr_scope_result = new.tr_scope_result

    try:
        doc_code = numbering_service.reserve_document(
            group_id=group["group_id"],
            doc_type=doc_type,
            module=module,
        )
    except RuntimeError as exc:
        return _fail(503, f"Numbering lock timeout. Please retry shortly.: {exc}")

    canonical_doc_id = _build_doc_id(group["group_id"], doc_code)
    try:
        _, seq = parse_doc_code(doc_code)
    except ValueError:
        m = re.search(r"(\d+)$", doc_code)
        seq = int(m.group(1)) if m else 0
    project_settings = db_projects.get_settings(project)
    branch = (project_settings.get("branch") or "main").strip() if project_settings else "main"
    stored_path = _resolve_storage_path(
        project, module, group, canonical_doc_id, branch=branch, doc_type=doc_type,
    )

    try:
        stored_path.parent.mkdir(parents=True, exist_ok=True)
        if tr2_body is not None:
            pass  # tr2_service.save writes after workflow slot registration.
        else:
            # task 2.2: the canonical body is the single normalized string
            # every guard above already checked — never the pre-normalization
            # bytes, whether they arrived as `content` or as a `doc_path` file.
            # Writing those directly (the previous shutil.move/write_text(content))
            # let a collapsed header pass every check against the normalized text
            # and then save the un-repaired original, silently diverging from what
            # change_summary reports below.
            # newline="" is not decoration: text mode translates every "\n" to
            # os.linesep, so on Windows an LF body would land as CRLF and an
            # already-CRLF body as CRCRLF. The stored bytes must be exactly the
            # bytes that were normalized and checked.
            _write_submission_body(
                stored_path,
                body_for_guards if body_for_guards is not None else (_probed_submission_text or ""),
            )
            # the `doc_path` source (always inside the token scratch,
            # validate_doc_path) is no longer unlinked here. It used to go before the DB
            # registration below, so a failed db_docs.create / add_questions rolled back the
            # stored copy too and left neither file. The source now stays in the token
            # scratch and is reclaimed by the system scratch retention sweep.
    except OSError as exc:
        return _fail(500, f"Storage error: {exc}")

    try:
        file_content_for_title = stored_path.read_text(encoding="utf-8")
    except OSError:
        file_content_for_title = content if isinstance(content, str) else ""
    if title_override:
        extracted_title = title_override
    else:
        extracted_title = _extract_title_from_content(file_content_for_title) or canonical_doc_id

    # ── Step 7: DB registration ──────────────────────────────────────────────────────
    now = now_iso()
    # Persist related_doc_ids in meta JSON, along with the body fingerprint
    # ("content_sha256") so a later cross-group duplicate submission can be detected by
    # find_by_content_fingerprint. Insertion order keeps the value a stable substring
    # ('"content_sha256": "<hash>"') regardless of related_doc_ids, which the LIKE match
    # relies on (no schema migration; dialect-portable).
    meta_payload: dict = {}
    if related_doc_ids:
        meta_payload["related_doc_ids"] = related_doc_ids
    if fingerprints:
        meta_payload.update(fingerprints)
    # a pass/warn verdict is attached to the generated TR document and
    # looked up from the document detail view (a rejection has no document, so it goes
    # to events instead — see Step 5.7). Since this value is listed as-is on screen, the
    # list length is bounded here: putting the full reported/detected lists into meta
    # would balloon a single meta cell to tens of KB in a large group, and the screen
    # collapses it anyway.
    if tr_scope_result is not None:
        meta_payload["tr_scope"] = _tr_scope_meta(tr_scope_result)
    # A TS/TSR registered now cannot change source: mark it so its detail draws no scope card.
    meta_payload.update(tr_scope_service.read_only_source_marker(doc_type))
    # record the corruption/fingerprint bypass reason for audit purposes
    # (no new column/migration).
    _force_encoding_reason = str(body.get("force_encoding_reason") or "").strip()
    if _force_encoding_reason:
        meta_payload["force_encoding_reason"] = _force_encoding_reason
    if new.commit_message_styled:
        meta_payload[commit_style.MARK] = True
    meta_value = json.dumps(meta_payload) if meta_payload else None
    # 081: freeze who authored this document at creation time. token_rec.ai_run_id
    # is only ever set on tokens issued to an AI run (0075) — an unmanned/manual token
    # leaves it unset, so origin_ai_run_id/origin_provider_name stay null rather than
    # guessing "human" or a provider.
    _origin_run_id = token_rec.get("ai_run_id")
    _origin_provider_name = _resolve_origin_provider_name(_origin_run_id)
    from flowgate.infra.storage.files import file_identity
    submission_file_identity = file_identity(stored_path) if stored_path.exists() else None

    new.canonical_doc_id = canonical_doc_id
    new.seq = seq
    new.branch = branch
    new.stored_path = stored_path
    new.extracted_title = extracted_title
    new.now = now
    new.meta_value = meta_value
    new.origin_run_id = _origin_run_id
    new.origin_provider_name = _origin_provider_name
    new.submission_file_identity = submission_file_identity
    return None


def register(new: NewSubmission, body: dict) -> Optional[JSONResponse]:
    """Step 7: the document row with its questions, event, workflow slot and review status."""
    project = new.project
    module = new.module
    doc_type = new.doc_type
    prev_doc_id = new.prev_doc_id
    commit_message_draft = new.commit_message_draft
    token_rec = new.token_rec
    actor_user_id = new.actor_user_id
    group = new.group
    tr2_body = new.tr2_body
    canonical_doc_id = new.canonical_doc_id
    seq = new.seq
    branch = new.branch
    stored_path = new.stored_path
    extracted_title = new.extracted_title
    now = new.now
    meta_value = new.meta_value
    _origin_run_id = new.origin_run_id
    _origin_provider_name = new.origin_provider_name
    submission_file_identity = new.submission_file_identity
    from flowgate.infra.storage.files import remove_owned_file

    def register_new():
        tr2_saved = None
        try:
            created_doc = db_docs.create({
                "doc_id": canonical_doc_id,
                "project_id": project,
                "module": module,
                "group_id": group["group_id"],
                "type_code": doc_type,
                "seq": seq,
                "title": extracted_title,
                "file_path": to_storage_relative(stored_path, project),
                "status": "open",
                "owner_id": actor_user_id,
                "triggered_by": prev_doc_id,
                "revision_no": 0,
                "created_at": now,
                "updated_at": now,
                "meta": meta_value,
                "commit_message": commit_message_draft,
                "origin_provider_name": _origin_provider_name,
                "origin_ai_run_id": _origin_run_id,
                # The TR2 canonical path is derived from the row (tr2_service.canonical_path_for_doc),
                # so the row must name the branch directory its file is stored under.
                **({"branch": branch} if tr2_body is not None else {}),
            })
            # / the design type ①: create document + query together. The AI
            # worker attaches low-confidence points as queries on that document
            # (asker_kind='ai'). On failure, roll back the document and file.
            new_questions = body.get("questions")
            if new_questions:
                from flowgate.workspace.question import q as q_service
                created_doc["question_precheck"] = q_service.add_questions(
                    doc_id=canonical_doc_id,
                    questions=new_questions,
                    asker_kind="ai",
                    project_id=project,
                    notify_audience=actor_user_id,
                    asker_provenance={"ai_run_id": _origin_run_id, "actual_provider_name": _origin_provider_name},
                    document_accompanied=True,
                )
        except Exception as exc:
            # storage/DB rollback: q_service validation failures must not leave a half-created
            # document, and their client-facing 4xx status must survive this route boundary.
            try:
                remove_owned_file(stored_path, submission_file_identity)
            except OSError:
                pass
            try:
                db_docs.delete(canonical_doc_id)
            except Exception:
                pass
            if isinstance(exc, HTTPException):
                detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
                return _fail(exc.status_code, detail)
            return _fail(500, f"DB registration error: {exc}")

        db_events.create({
            "event_type": "action_taken",
            "project_id": project,
            "group_id": group["group_id"],
            "document_id": None,
            "actor_user_id": actor_user_id,
            "from_state": None,
            "to_state": "open",
            "metadata": json.dumps({"action_code": "doc_created", "doc_id": canonical_doc_id}),
        })

        # ── Step 7.5: Workflow head processing (M: auto-complete / others: pending-review transition) ──────
        # T823: head-slot registration is best-effort (inside try/except);
        #       doc_review_status transition is mandatory for non-M (outside try/except).
        # /: auto-complete types (M memo, CH conversation) are the
        # single source of truth in AUTO_COMPLETE_TYPES; the literal "M" branches below
        # generalize to set membership so CH takes the same non-gate path as M.
        from flowgate.workspace.document.core.routes import AUTO_COMPLETE_TYPES
        try:
            from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq
            from flowgate.flow.workflow.pipeline.service import register_workflow_result
            head_item = _db_wfseq.get_pending_head_by_group(group["group_id"], project)
            if head_item is not None and head_item.get("type") == doc_type.upper():
                if doc_type.upper() in AUTO_COMPLETE_TYPES:
                    # M (memo) / CH (conversation): review step not needed — fill the
                    # result slot. Approval is set unconditionally below.
                    _db_wfseq.set_item_result_doc_id(head_item["id"], canonical_doc_id)
                    # NOTE: do NOT silently finalize here even when this memo fills the
                    # last pending slot. AC (final approval) is an explicit review step.
                    # With no pending slots left, head resolution surfaces AC/pending so the final-approval
                    # screen appears; wf_done is set only when AC is approved.
                    # the inbox path previously called mark_sequence_done +
                    # set the parent R to wf_done here, bypassing the AC gate and the
                    # "all steps approved" guard (a memo as the final slot finalized the
                    # whole workflow without review). Keep this aligned with the document approval path.
                else:
                    # Non-auto-complete with a matching head: register result slot.
                    # Status transition is handled unconditionally below (T823).
                    register_workflow_result(
                        item_id=head_item["id"],
                        registered_path=to_storage_relative(stored_path, project),
                        registered_doc_id=canonical_doc_id,
                        registered_at=now,
                        actor_user_id=actor_user_id,
                    )
        except Exception:
            pass

        # (L-AUTO): auto-complete types are created already-approved
        # regardless of whether a matching pending head slot existed above. A standalone-
        # opened conversation (CH) has no pre-seeded head, so without this its
        # doc_review_status would leak NULL — violating "approved on creation"
        #. Idempotent for M (already approved above).
        if doc_type.upper() in AUTO_COMPLETE_TYPES:
            try:
                from flowgate.workspace.document.repository import documents as _db_docs_ac
                _db_docs_ac.update(canonical_doc_id, {"doc_review_status": "approved"})
            except Exception:
                pass

        if tr2_body is not None:
            try:
                tr2_saved = tr2_service.create(
                    canonical_doc_id, tr2_body, actor=actor_user_id,
                    origin=tr2_service.ORIGIN_AI, token_id=token_rec.get("token_id"))
            except tr2_service.Tr2ValidationError as exc:
                db_docs.delete(canonical_doc_id)
                payload = error_payload(exc.code, details=exc.details)
                payload["help_url"] = "/flowgate/api/v1/help/items/authoring_guide/TR2"
                return JSONResponse(status_code=TR2_ERRORS[exc.code].http_status, content=payload)

        # T823: all non-auto-complete inbox docs must reach pending_review regardless of head.
        if doc_type.upper() not in AUTO_COMPLETE_TYPES:
            from flowgate.flow.workflow.pipeline.service import transition_document_review
            transition_document_review(
                doc_id=canonical_doc_id,
                action="submit",
                actor_user_id=actor_user_id,
                user_permissions={"document.update"},
            )

        return created_doc, tr2_saved

    if tr2_body is not None:
        from flowgate.flow.graph.ports.card_document_ports import dedicated_write
        try:
            registration = dedicated_write("tr2_registration", group["group_id"], canonical_doc_id,
                                           stored_path, register_new)
        except Exception:
            return _fail(500, "TR2 registration failed.")
    else:
        registration = register_new()
    if isinstance(registration, JSONResponse):
        return registration
    new.created_doc, new.tr2_saved = registration
    return None
