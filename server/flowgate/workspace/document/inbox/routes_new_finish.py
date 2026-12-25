"""Screen events and the answer of a registered new document (``action: new``).

Split out of ``routes.py``, whose ``_handle_new`` runs both after the token is consumed.
"""
from __future__ import annotations

from flowgate.workspace.document.repository import documents as db_docs

from flowgate.workspace.document.inbox.routes_checks import _build_change_summary, _record_change_summary
from flowgate.workspace.document.inbox.routes_new_checks import NewSubmission


def publish_events(new: NewSubmission) -> None:
    """Tell the open screens about the document. Never raises."""
    project = new.project
    doc_type = new.doc_type
    prev_doc_id = new.prev_doc_id
    actor_user_id = new.actor_user_id
    group = new.group
    canonical_doc_id = new.canonical_doc_id
    stored_path = new.stored_path
    extracted_title = new.extracted_title

    # ── Step 9: Screen push (Phase 2) ──────────────────────────────────────────
    try:
        from flowgate.infra.events.publisher import publish_event_threadsafe, FlowEvent
        from flowgate.infra.events.event_types import EventType
        from flowgate.workspace.project.flows.routes import get_next_action_candidates

        def _push():
            base = dict(project=project, group_id=group["group_id"],
                        doc_id=canonical_doc_id, audience=actor_user_id)
            publish_event_threadsafe(FlowEvent(
                event_type=EventType.FILE_EXPLORER_REFRESH,
                payload={"operation": "created", "stored_path": str(stored_path)},
                **base,
            ))
            doc_rec = db_docs.get_by_id(canonical_doc_id)
            publish_event_threadsafe(FlowEvent(
                event_type=EventType.DOCUMENT_EXPLORER_REFRESH,
                payload={"operation": "created", "doc_id": canonical_doc_id,
                         "type": doc_type, "title": extracted_title,
                         "status": "open", "revision_no": 0},
                **base,
            ))
            publish_event_threadsafe(FlowEvent(
                event_type=EventType.GROUP_VIEW_REFRESH,
                payload={"group_id": group["group_id"], "reason": "document_added"},
                **base,
            ))
            # M026 Fix-4: SSE broadcast on None → pending_review transition.
            # : auto-complete types (M/CH) never reach pending_review,
            # so generalize the literal "M" guard to set membership.
            from flowgate.workspace.document.core.routes import AUTO_COMPLETE_TYPES
            if (
                doc_type.upper() not in AUTO_COMPLETE_TYPES
                and doc_rec
                and doc_rec.get("doc_review_status") == "pending_review"
            ):
                from flowgate.infra.events.publisher import broadcast_event_threadsafe
                broadcast_event_threadsafe(FlowEvent(
                    event_type=EventType.DOC_REVIEW_STATUS_CHANGED,
                    payload={
                        "doc_id": canonical_doc_id,
                        "prev_status": None,
                        "next_status": "pending_review",
                        "rejection_reason": None,
                    },
                    audience="*",
                    doc_id=canonical_doc_id,
                    project=project,
                    group_id=group["group_id"],
                ))
            candidates = get_next_action_candidates(group["group_id"])
            if candidates:
                publish_event_threadsafe(FlowEvent(
                    event_type=EventType.NOTIFICATION_NEW_ACTION_CANDIDATE,
                    payload={"doc_id": canonical_doc_id, "type": doc_type,
                             "title": extracted_title, "candidates": candidates},
                    **base,
                ))
            # Q-registration-only event (when doc_type='Q')
            if doc_type.upper() == "Q":
                publish_event_threadsafe(FlowEvent(
                    event_type=EventType.QNA_Q_REGISTERED,
                    payload={"q_doc_id": canonical_doc_id, "prev_doc_id": prev_doc_id,
                             "title": extracted_title, "status": "open"},
                    **base,
                ))

        # _push is now synchronous and the *_threadsafe publishers
        # schedule onto the captured main loop themselves, so the old
        # get_event_loop/ensure_future/asyncio.run dance is gone. That dance was
        # also unsound from a worker thread: it would have built a NEW loop and
        # published into queues owned by the main loop, delivering nothing —
        # exactly the failure publish_event_threadsafe was written to fix.
        _push()
    except Exception as _push_exc:
        import LogAssist.log as logger
        logger.warning(f"[inbox new] Step 9 SSE publish failed (ignored): {_push_exc}")


def build_response(new: NewSubmission) -> dict:
    """The body of the 201 answer; its change summary is recorded as well."""
    token_rec = new.token_rec
    normalizations = new.normalizations
    tr2_body = new.tr2_body
    worktree_untracked = new.worktree_untracked
    canonical_doc_id = new.canonical_doc_id
    stored_path = new.stored_path
    tr2_saved = new.tr2_saved

    # ── Step 10: Response ─────────────────────────────────────────────────────────
    resp_content: dict = {
        "ok": True,
        "doc_id": canonical_doc_id,
        "stored_path": str(stored_path),
        "message": f"{canonical_doc_id} registered. You may end the session.",
    }
    if normalizations:
        resp_content["normalizations"] = normalizations
    # set 4 (scenario 15): counts the just-created file and attaches a change
    # summary. There is no old version to compare against, so before is null and
    # everything lands as an addition. The summary is not stored anywhere — it only
    # goes out in the response — so no new table or column is needed. Line numbers are
    # keyed to the **stored file**, so it re-reads stored_path rather than the sent
    # body — that way the outline lookup and the save summary agree on line numbers.
    if tr2_body is not None:
        spec = tr2_saved["body"]["edit_spec"]
        resp_content["change_summary"] = {
            "changed": f"edit {sum(e['kind'] == 'edit' for e in spec['edits'])}, "
                       f"create_file {sum(e['kind'] == 'create_file' for e in spec['edits'])}, "
                       f"deferred {len(spec['deferred'])}; {spec['termination']}; "
                       f"gate commands {len(spec['gate']['commands'])}"}
        resp_content.update({"doc_type": "TR2", "revision_no": tr2_saved["new_revision"],
                             "body": tr2_saved["body"]})
    else:
        resp_content["change_summary"] = _build_change_summary(
            doc_id=canonical_doc_id,
            after_path=stored_path,
            after_revision_no=0,
        )
    if worktree_untracked is not None:
        resp_content["worktree_untracked"] = worktree_untracked
    _record_change_summary(canonical_doc_id, tr2_saved["new_revision"] if tr2_body is not None else 0, resp_content["change_summary"], token_rec.get("issued_to"))
    return resp_content
