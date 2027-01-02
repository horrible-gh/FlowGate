"""``build_mention`` stage for the artifact registration section."""
from __future__ import annotations

import json
from typing import Optional

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.ai.source.tools import registry as tool_registry
from flowgate.ai.prompt.mention.submit_copy import (
    _CHANGED_FILES_REQUIRED_TEXT, _REJECTION_RESPONSE_PLACEHOLDER, _REJECTION_RESPONSE_REQUIRED_NOTICE,
    _SUBMIT_POINTER_TEXT,
)
from flowgate.ai.prompt.mention.build_mode import MentionMode


def _artifact_registration(
    *,
    mode: MentionMode,
    project: str,
    module: str,
    group: str,
    group_id: str,
    parent_type: str,
    parent_canonical_doc_id: str,
    parent_doc_id: str,
    parent_revision_no: int,
    parent_content_state: Optional[str],
    head_type: str,
    edit_reason: str,
    rejection_target: Optional[dict],
    raw_token: str,
    locale: str,
) -> tuple[str, Optional[dict], str]:
    """Return the section 5 body, the edit POST body (``None`` for a new document) and ``prev_doc_id``."""
    is_edit, review_row_id, base = mode.is_edit, mode.review_row_id, mode.base
    # ── Section 5: artifact registration ──────────────────────────────────────
    group_name_value = group_id or f"{project}.{module}.{group}"
    prev_doc_id_value = parent_canonical_doc_id or parent_doc_id
    if is_edit:
        post_body: dict = {
            "action": "edit",
            "project": project,
            "module": module,
            "group_name": group_name_value,
            "doc_id": prev_doc_id_value,
            "edit_reason": edit_reason,
            "content": "<Complete revised document content>",
            **({"expected_revision": parent_revision_no} if parent_content_state is not None else {}),
            # optional body fingerprint (proposal 4) + bypass door.
            "body_sha256": "<optional: sha256 hex of content, UTF-8 bytes>",
            "body_chars": "<optional: character count of content>",
            "force_encoding_reason": "<optional: only if a genuinely-flagged content must go through anyway>",
        }
        # Rejection rework: the resubmission must carry the worker's
        # response to the rejection as a field SEPARATE from `content`. The JSON
        # placeholder below is no longer the only prompt for it —
        # `_REJECTION_RESPONSE_REQUIRED_NOTICE`, inlined right above the POST example
        # via `rejection_required_notice`, states in worker-facing prose that the field
        # is required, distinct from `content`, and rejected with 422 when blank.
        # The server (inbox_routes pre-validation → pipeline_service
        # .resolve_rejection_target, folded into the Step 6/7 revision CAS — 0468
        # ) then records the answer against the same rejection_history
        # item this mention names below; an unresolvable target is rejected with 409
        # before anything is saved.
        rejection_required_notice = ""
        if edit_reason == "rejected":
            post_body["rejection_response"] = _REJECTION_RESPONSE_PLACEHOLDER[
                template_provision.normalize_locale(locale)
            ]
            # name the rejection this response
            # answers with the SAME priority the server's resolve_rejection_target uses —
            # an explicit `rejection_id` first, the legacy `review_id` when that is
            # absent, and the latest `rejection_history` item when neither identifier is
            # given. `rejection_target` is the single source for both what the "## Human
            # rejection (latest)" section above prints and what is sent here, so display
            # and answer can never name different rejections. `review_row_id` was
            # resolved above, from the SAME query that produced the `current_review` this
            # mention prints in "## Automated review feedback" — it is used only as a
            # compatibility fallback for low-level callers that supply no
            # `rejection_target` at all. Unidentifiable → the field is omitted rather than
            # invented, and the server keeps its legacy latest-item fallback instead of
            # matching against a made-up identifier.
            if rejection_target is not None:
                rejection_id = rejection_target.get("rejection_id")
                if isinstance(rejection_id, str) and rejection_id.strip():
                    post_body["rejection_id"] = rejection_id.strip()
                if "review_id" in rejection_target:
                    post_body["review_id"] = rejection_target.get("review_id")
            elif review_row_id is not None:
                # Compatibility for low-level callers that have not supplied parent history.
                post_body["review_id"] = review_row_id
            rejection_required_notice = (
                "\n" + _REJECTION_RESPONSE_REQUIRED_NOTICE[
                    template_provision.normalize_locale(locale)
                ] + "\n"
            )
        loc = template_provision.normalize_locale(locale)
        registration_context = {key: value for key, value in post_body.items()
                                if key not in {"content", "body_sha256", "body_chars", "force_encoding_reason"}}
        s5_body = (
            f"Artifact registration: POST {base}/inbox\n"
            f"Authorization: Bearer {raw_token}\n"
            + _SUBMIT_POINTER_TEXT[loc].format(url=f"{base}/help/items/submit/format") + "\n"
            + "Submission context (send complete document content):\n"
            + json.dumps(registration_context, ensure_ascii=False, indent=2)
            + rejection_required_notice
            + "\nInspect change_summary after a successful save; report refusals honestly."
        )
        if str(parent_type or "").upper() in tool_registry.SOURCE_WRITE_STEP_TYPES:
            s5_body += "\n" + _CHANGED_FILES_REQUIRED_TEXT[loc].format(url=f"{base}/help/items/submit/changed_files")
    else:
        post_body = None
        # The request format, the field-by-field
        # example and the dry-run guide now live behind the `submit` help item, which
        # already builds this exact body (including the TR content/commit_message
        # placeholders) for every action_scope. The mention keeps the token-specific address, credential, and
        # the FACT (not the format) that a TR submission must carry a changed-files
        # section.
        doc_type_value = head_type if head_type else "<Sequence undecided>"
        loc = template_provision.normalize_locale(locale)
        s5_body = (
            f"Artifact registration: POST {base}/inbox\n"
            f"Authorization: Bearer {raw_token}\n"
            f"\n"
            f"{_SUBMIT_POINTER_TEXT[loc].format(url=f'{base}/help/items/submit/format')}"
        )
        if str(doc_type_value).upper() in tool_registry.SOURCE_WRITE_STEP_TYPES:
            s5_body += "\n" + _CHANGED_FILES_REQUIRED_TEXT[loc].format(
                url=f"{base}/help/items/submit/changed_files"
            )
        # Keep the response contract inline so the worker knows to inspect it.
        s5_body += (
            "\nA successful new/edit response includes `change_summary`. Inspect it "
            "before continuing to confirm the saved lines and sections match your intent."
        )
    return s5_body, post_body, prev_doc_id_value
