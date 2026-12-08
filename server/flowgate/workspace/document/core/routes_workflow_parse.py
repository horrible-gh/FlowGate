"""Workflow step parsing of a documents row for the documents router.

Moved out of ``routes.py`` unchanged; ``routes.py`` re-exports every name.
"""
from __future__ import annotations

import json as _json
from typing import Optional
from flowgate.workspace.document.core import service as document_service
from flowgate.workspace.document.core.roots import live as _live_root
from flowgate.workspace.document.core.constants import (
    AUTO_COMPLETE_TYPES,
)

from flowgate.workspace.document.core.routes_common import WORKFLOW_ROOT_TYPES, _GROUP_DOC_SCAN_LIMIT


# ── Internal helpers ─────────────────────────────────────────────────────────────────

def _parse_doc_workflow(doc: dict) -> dict:
    """Parse the workflow_steps JSON string from a documents row into a list.

    For non-root documents, find the R/B workflow root in the same group and
    attach its workflow metadata for sequence/action-bar display.
    """
    raw = doc.get("workflow_steps")
    parsed: Optional[list] = None
    if isinstance(raw, str):
        try:
            parsed = _json.loads(raw)
        except Exception:
            parsed = None
    elif isinstance(raw, list):
        parsed = raw

    out: dict = {
        **doc,
        "workflow_steps": parsed,
    }
    if doc.get("type_code") in WORKFLOW_ROOT_TYPES:
        out["workflow_root_type"] = doc.get("type_code")

    # rejection_history: DB TEXT → list
    raw_history = doc.get("rejection_history")
    if isinstance(raw_history, str):
        try:
            parsed_history = _json.loads(raw_history)
            if not isinstance(parsed_history, list):
                parsed_history = []
        except (ValueError, TypeError):
            parsed_history = []
    elif isinstance(raw_history, list):
        parsed_history = raw_history
    else:
        parsed_history = []
    # attach the same AI provider evidence api/v1/document_routes
    # attaches (rejection_provider/response_provider), via the one shared function, so
    # the console UI and the T-API worker view of the same rejection cannot disagree.
    from flowgate.flow.workflow.pipeline.service import enrich_rejection_history_provenance
    from flowgate.workspace.document.repository import document_reviews as _db_reviews_actor
    # (T-1): each item also tells its actors (the AI, the issuer as requested_by only).
    out["rejection_history"] = [_db_reviews_actor.rejection_actors(item)
                                for item in enrich_rejection_history_provenance(parsed_history)]

    # read the group's document list **once, first**, and let the R/B root lookup and
    # the head decision below share that result. Previously the root was fetched by two narrow
    # queries (R, then B) and then the same group's whole document list was read again — even
    # though the latter fully contains the former. Up to 3 → 1 per document response.
    #
    # ``list_documents`` sorts identically for both calls (``ORDER BY updated_at DESC``), so
    # picking the first R (or first B) from the list yields the same row as ``type_code=R,
    # limit=1`` — **only when the list was not truncated.** Past 100 documents in a group the
    # root may lie outside those 100, and it falls back to the old narrow query.
    group_head = None
    candidates: list = []  # all group docs; also used for 'pending' derivation below
    if doc.get("project_id") and doc.get("group_id"):
        from flowgate.workspace.document.repository import documents as _db_docs_chain
        try:
            candidates = _db_docs_chain.list_documents(
                project_id=doc["project_id"],
                group_id=doc["group_id"],
                limit=_GROUP_DOC_SCAN_LIMIT,   # group sizes are tiny; we filter in Python below
            )
        except Exception:
            candidates = []
    _candidates_truncated = len(candidates) >= _GROUP_DOC_SCAN_LIMIT

    if doc.get("type_code") not in WORKFLOW_ROOT_TYPES and doc.get("group_id") and doc.get("project_id"):
        from flowgate.workspace.document.repository import documents as _db_docs
        try:
            # only a live root (R/B, not cancelled, not succeeded) is the parent.
            live = _live_root.live_roots(candidates)
            roots = [c for c in live if c.get("type_code") == "R"][:1]
            if not roots:
                roots = [c for c in live if c.get("type_code") == "B"][:1]
            if not roots and (_candidates_truncated or not candidates):
                # The list was truncated or unreadable — absence cannot be concluded, so check.
                roots = _db_docs.list_live_roots(
                    doc["project_id"], doc["group_id"], "R", limit=1,
                ) or _db_docs.list_live_roots(
                    doc["project_id"], doc["group_id"], "B", limit=1,
                )
            if roots:
                parent_root = roots[0]
                root_doc_id = parent_root.get("doc_id")
                out["parent_root_doc_id"] = root_doc_id
                out["workflow_root_type"] = parent_root.get("type_code")
                # Kept for older clients until the response contract is fully renamed.
                out["parent_r_doc_id"] = root_doc_id
                if not parsed:
                    parent_raw = parent_root.get("workflow_steps")
                    if isinstance(parent_raw, str):
                        try:
                            out["workflow_steps"] = _json.loads(parent_raw)
                        except Exception:
                            pass
                    elif isinstance(parent_raw, list):
                        out["workflow_steps"] = parent_raw
        except Exception:
            pass

    # Resolve group head by direct documents-table lookup (PM 4-step spec, T818).
    # NOT using workflow_sequence_items.result_doc_id (rejected by PM thrice).
    # the document list was already read above (``candidates``); this only filters it.
    #
    # The two constants are defined here, not inside the try. They used to sit in the lookup
    # block, so if the lookup raised, the head decision below blew up with NameError — a worse
    # failure than not reading the list. They are independent of the list and must always exist.
    NON_HEAD_TYPES = WORKFLOW_ROOT_TYPES | {"Q"} | AUTO_COMPLETE_TYPES
    APPROVED_STATUSES = {"approved", "wf_done"}
    # Filter: workflow-step docs only, not yet approved.
    # Auto-complete types (memos) are never an actionable head — invariant
    # guard so an existing memo can never surface as the head regardless of
    # its stored status (B / defence-in-depth alongside the reopen guard).
    in_progress = [
        c for c in candidates
        if c.get("type_code") not in NON_HEAD_TYPES
        and c.get("status") != "archived"
        and (c.get("doc_review_status") is None
             or c.get("doc_review_status") not in APPROVED_STATUSES)
    ]
    # Pick the earliest-seq in-progress doc (the next step in workflow order).
    in_progress.sort(key=lambda c: (c.get("seq") or 0))
    group_head = in_progress[0] if in_progress else None

    final_approved = (
        doc.get("doc_review_status") == "wf_done"
        or any(
            _live_root.is_live_root(c)                      # 
            and c.get("doc_review_status") == "wf_done"
            for c in candidates
        )
    )
    out["is_final_approved"] = final_approved
    # (rework): a disposed group is recorded by a file-less DC document
    # (process_service.dispose_group) — the requirement stays wf_in_progress and the
    # group status is untouched, so the DC document is the only reliable discard marker
    # (same signal the dashboard exclusion uses). Surface it so the client can collapse
    # the review/workflow action bar for every document in a discarded group.
    out["group_disposed"] = any(
        c.get("type_code") == "DC" for c in candidates
    )
    out["is_editable"] = document_service.is_document_editable(
        doc,
        final_approved=final_approved,
    )

    # D030 §3.5: single-shot sequence lookup — reused for 'pending' derivation below
    # and workflow_steps / next_step_exists population (T818; no sequence-walk).
    root_doc_id_for_head = (
        doc["doc_id"]
        if doc.get("type_code") in WORKFLOW_ROOT_TYPES
        else out.get("parent_root_doc_id") or out.get("parent_r_doc_id")
    )
    if _live_root.is_succeeded_root(doc):
        # a succeeded root reads the head of the live root at its chain's end.
        root_doc_id_for_head = _live_root.live_end_doc_id(
            doc, {c["doc_id"]: c for c in candidates if c.get("doc_id")} if not _candidates_truncated else None,
        ) or doc["doc_id"]
    seq_items: list = []
    _seq_found = False
    if root_doc_id_for_head:
        from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq
        try:
            _seq = _db_wfseq.get_sequence_by_doc_id(root_doc_id_for_head)
            if _seq:
                seq_items = _db_wfseq.get_sequence_items(_seq["id"]) or []
                _seq_found = True
        except Exception:
            pass

    def _effective_head_from_seq_items(items: list[dict]) -> dict | None:
        review_by_doc_id = {
            c.get("doc_id"): c.get("doc_review_status")
            for c in candidates
            if c.get("doc_id")
        }

        # (the earlier change): a *pending* (not-yet-created) auto-approve slot (M / CH)
        # IS an actionable "create next document" step — it just auto-approves on
        # creation. Excluding it from `pending` made the resolver return None when the
        # only remaining slot was a memo/chat, which collapsed the head to the synthetic
        # AC gate (action bar showed [final approval] instead of [create document]).
        # The canonical SSOT (workflow_sequences.get_effective_head) does NOT type-filter
        # the `result_doc_id IS NULL` branch, so the action-bar head diverged from the
        # head that create_next_empty / worker inbox actually advance to. Align them:
        # keep excluding REALIZED auto-approve docs (T818 invariant — an existing memo
        # never re-surfaces as head) but allow PENDING M / CH as head candidates.
        pending_non_head = NON_HEAD_TYPES - AUTO_COMPLETE_TYPES  # roots + Q only
        linked: list[tuple[dict, int]] = []
        pending: list[tuple[dict, int]] = []
        for index, item in enumerate(items):
            item_type = item.get("type")
            result_doc_id = item.get("result_doc_id")
            if result_doc_id:
                result_review = item.get("result_doc_review_status")
                if result_review is None:
                    result_review = review_by_doc_id.get(result_doc_id)
                if item_type not in NON_HEAD_TYPES and result_review not in APPROVED_STATUSES:
                    linked.append((item, index))
            elif item_type not in pending_non_head:
                pending.append((item, index))

        sort_key = lambda pair: (pair[0].get("sort_order", pair[1]), pair[1])
        if linked:
            linked.sort(key=sort_key)
            return linked[0][0]
        if pending:
            pending.sort(key=sort_key)
            return pending[0][0]
        return None

    # Premature-AC guard: an already-opened AC (final-approval) document lingers
    # as an in_progress group doc after new pending steps are inserted before it
    # (sequence edit). It must NOT win head resolution while earlier actionable
    # slots are still unrealized — otherwise head_index lands at len(steps) and the
    # strip paints those empty steps 'done'. When the sequence still has an
    # unrealized non-AC slot, defer to the sequence head (resolved in the branch
    # below). The legitimate "all steps realized → AC head" case is preserved:
    # get_effective_head returns None there, so group_head stays the AC doc.
    if (
        group_head is not None
        and group_head.get("type_code") == "AC"
        and _seq_found
    ):
        _eff = _effective_head_from_seq_items(seq_items)
        if _eff and _eff.get("type") not in (None, "AC"):
            group_head = None

    if group_head is not None:
        out["workflow_head_doc_id"]            = group_head["doc_id"]
        out["workflow_head_doc_number"]        = group_head["doc_id"]
        out["workflow_head_doc_title"]         = group_head.get("title")
        out["workflow_head_doc_review_status"] = group_head.get("doc_review_status")
        out["workflow_head_type"]              = group_head.get("type_code")
        out["workflow_head_status"]            = "in_progress"
    elif doc.get("project_id") and doc.get("group_id"):
        # 'pending' if sequence has unrealized steps, 'done' if complete.
        # Applies to all doc types (NR158: removes T829's R-only restriction).
        if seq_items:
            # Next pending step from the sequence SLOTS (each has its own identity
            # + result_doc_id), via the same SSOT as create's get_effective_head.
            # NOT by matching document TYPE — type matching collapses repeated types
            # (e.g. M appearing twice) to one and skips the later occurrence, which
            # made the head disagree with create_next_empty for such workflows.
            eff_head = _effective_head_from_seq_items(seq_items)
            head_type = eff_head.get("type") if eff_head else None
            if head_type is not None:
                out["workflow_head_status"] = "pending"
                out["workflow_head_type"] = head_type
            else:
                # All actionable steps realized. The final approval (AC) is an
                # explicit step, not a document: keep the head at AC/pending until
                # the R doc is finalized (wf_done), then the workflow is done.
                root_done = any(
                    _live_root.is_live_root(c)              # 
                    and c.get("doc_review_status") == "wf_done"
                    for c in candidates
                )
                # Mandatory final-approval (AC) gate (M042 / the earlier change): every workflow ends
                # in an explicit final approval, even memo / auto-approved instruction chains.
                # When all document steps are realized + approved but final approval has NOT
                # happened yet, keep the head at AC/pending so the action bar surfaces the
                # [final approval] control. Only report 'done' once final approval is actually
                # performed — the root is finalized (wf_done) or an approved AC document exists.
                # (b39f6b8 had collapsed this to always-'done', auto-finalizing the workflow
                #  and removing the final-approval action — the regression in the earlier change.)
                ac_done = any(
                    c.get("type_code") == "AC"
                    and c.get("status") != "archived"
                    and c.get("doc_review_status") in APPROVED_STATUSES
                    for c in candidates
                )
                if root_done or ac_done:
                    out["workflow_head_status"] = "done"
                else:
                    out["workflow_head_type"] = "AC"
                    out["workflow_head_status"] = "pending"
        else:
            # seq_items is empty. Two very different situations collapse here — keep
            # them apart:
            #  • _seq_found True  → the sequence ROW exists but every item was deleted
            #    (a decided workflow emptied of all steps — the the regression "decided but empty" zombie).
            #    This is NOT a finished workflow: the only legitimate terminal state is the
            #    AC (final-approval) gate (M042 / the earlier change). Reporting 'done' here made the
            #    strip paint [done] and let the group chain advance past a broken/empty
            #    workflow. Report a distinct 'empty' status so the client routes to recovery
            #    ([edit sequence]) instead of [done]/auto-advance.
            #  • _seq_found False → no sequence at all (undecided root, or a non-workflow
            #    doc with no R parent). Preserve the pre-existing terminal 'done' fallback
            #    (NR158 — test_n158_non_r_no_seq_items_fallback_done).
            out["workflow_head_status"] = "empty" if _seq_found else "done"

    # Populate workflow_steps and next_step_exists from the already-fetched seq_items.
    if _seq_found:
        if not out.get("workflow_steps") and seq_items:
            steps = [item.get("type") for item in seq_items if item.get("type")]
            if steps:
                out["workflow_steps"] = steps
        # Resolve the head's POSITION in the sequence (workflow_head_index) by
        # slot IDENTITY, so the strip can colour the correct cell when a type
        # repeats (e.g. M twice). Matching by type alone hits the first M and
        # mis-colours the strip.
        eff_head_type = out.get("workflow_head_type")
        head_doc_id = out.get("workflow_head_doc_id")
        head_idx = None
        if head_doc_id:
            # in-progress existing doc → the slot it is registered to
            for i, item in enumerate(seq_items):
                if item.get("result_doc_id") == head_doc_id:
                    head_idx = i
                    break
        if head_idx is None and eff_head_type:
            # pending step → first not-yet-realized slot of this type
            for i, item in enumerate(seq_items):
                if item.get("type") == eff_head_type and not item.get("result_doc_id"):
                    head_idx = i
                    break
        if eff_head_type == "AC" and head_idx is None:
            head_idx = len([it for it in seq_items if it.get("type")])
        out["workflow_head_index"] = head_idx
        # Resolve the VIEWED doc's own slot index (workflow_self_index) by slot
        # identity, so the DocInfoPanel "next" box can find the step that follows
        # THIS doc even when its type repeats (e.g. M at slots 1 and 4). A client
        # type-based indexOf collapses repeats to the first slot. None when the
        # viewed doc is not a realized step slot (R / AC / not yet registered).
        self_idx = None
        _self_doc_id = doc.get("doc_id")
        for i, item in enumerate(seq_items):
            if item.get("result_doc_id") == _self_doc_id:
                self_idx = i
                break
        out["workflow_self_index"] = self_idx
        # next_step_exists = there IS a head step to advance to — NOT "a step after the
        # head". A present head_idx already means an advanceable step (the next doc to
        # create/approve, or the synthetic AC final-approval head whose head_idx is
        # len(steps)). b39f6b8 changed this to `head_idx < step_count - 1`, which goes
        # False whenever the head is the LAST sequence slot — i.e. the last real doc
        # before the (synthetic, off-sequence) AC gate. Concretely, group test.test.0007
        # has steps [N,NR,T,TR] with TR pending (head_idx=3, step_count=4): 3 < 3 is
        # False, so the action bar blanked on every approved doc whose next step is TR
        # (next-next = final approval). This is the the earlier change regression the prior fix
        # missed — restored to the pre-b39f6b8 semantics.
        if eff_head_type == "AC":
            out["next_step_exists"] = True
        else:
            out["next_step_exists"] = head_idx is not None

    return out
