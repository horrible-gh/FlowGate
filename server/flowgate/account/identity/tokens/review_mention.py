"""Token issuance: the merge-review conversation mention and the current revision's stored review.

Split out of ``routes``; ``routes`` re-exports every name defined here.
"""
from __future__ import annotations

import json
from typing import Optional

from flowgate.delivery.gate.merge import review_messages
from flowgate.account.identity.tokens.conflict_mention import (
    _build_write_plan_section,
    git_service,
    terminal_prompt,
)


# How much of the approval screen's chat is replayed to
# the run answering it, and how much of one turn survives the replay. Both caps exist so a
# long review cannot push the task section out of a model's context, not for privacy.
_REVIEW_CONVERSATION_MAX_TURNS = 20
_REVIEW_CONVERSATION_MAX_TURN_CHARS = 1500
_REVIEW_CONVERSATION_MAX_FILES = 80


def _build_review_conversation_mention(
    *,
    group_id: Optional[str],
    project_id: str,
    merge_id: int,
    raw_token: str,
    api_base_url: str,
    write_requested_by_human: bool = False,
    allow_test_edits: bool = False,
    locale: str = "ko",
) -> Optional[str]:
    """The prompt for a merge-review CONVERSATION turn.

    A question typed into the approval screen used to be launched with
    `_build_conflict_mention`: "two branches changed the same lines, resolve every
    conflict, produce complete file contents, call the bound resolve endpoint", followed
    by a conflict-session dump that is empty by then -- the conflicts were resolved before
    the review even opened. Nothing in it said a human was waiting for an answer, and not
    one turn of the conversation was included. So the run did what it was told: it reported
    "conflict_count: 0, chunks: [], there is nothing to resolve, tell me what is confusing",
    it could not resolve "what was the problem THIS time?" to anything, and when it obeyed
    the endpoint instruction anyway its submission re-froze the candidate -- which made its
    own answer stale and deleted it. This mention replaces all three: the task is to answer,
    the conversation is replayed, and there is no resolve endpoint in it (resolve_conflicts
    refuses one from this run regardless).
    """
    _owner_group, owner_project = git_service.merge_session_owner_args(merge_id, group_id)
    brief = (
        git_service.review_conversation_brief(None, merge_id, project_id=owner_project)
        if owner_project else git_service.review_conversation_brief(group_id, merge_id)
    )
    if not brief:
        return None

    changes = brief.get("changes") or []
    shown = changes[:_REVIEW_CONVERSATION_MAX_FILES]
    changed_lines = "\n".join(
        f"- {(row.get('status') or '?')} {row.get('path')}" for row in shown
    ) or "- (no changed paths recorded)"
    if len(changes) > len(shown):
        changed_lines += f"\n- ... and {len(changes) - len(shown)} more"

    turns = (brief.get("conversation") or [])[-_REVIEW_CONVERSATION_MAX_TURNS:]
    lines = []
    for index, turn in enumerate(turns, start=1):
        who = "reviewer" if turn.get("role") == "human" else "you (AI)"
        status = turn.get("status") or ""
        tag = f" [{status}]" if status and status != "accepted" else ""
        body = " ".join((turn.get("message") or "").split())
        if len(body) > _REVIEW_CONVERSATION_MAX_TURN_CHARS:
            body = body[:_REVIEW_CONVERSATION_MAX_TURN_CHARS] + " ...(truncated)"
        # work item 4 / the design: two shapes live in this log at once and
        # both have to replay. A turn WITH `message_code` is a server notice -- rendered
        # here, in this run's locale -- and its `message`, when there is one, is the
        # previous run's own answer, which is content and stays verbatim on its own line.
        # A turn WITHOUT a code is a legacy record (or a human/AI message) and is read
        # exactly as it was stored. Neither shape may produce an empty line: a turn with
        # no code and no text still says what state it ended in.
        # Rejection finding: only `body` used to be bounded here, so a large
        # write plan's `paths` -- interpolated verbatim into the rendered notice -- made
        # this line unbounded where the old stored `message` sentence would have been
        # truncated. The rendered notice gets the SAME cap, applied separately from body's.
        code = turn.get("message_code")
        if code:
            notice = " ".join(review_messages.render_turn_message(
                code, turn.get("message_params"), locale, status,
            ).split())
            if len(notice) > _REVIEW_CONVERSATION_MAX_TURN_CHARS:
                notice = notice[:_REVIEW_CONVERSATION_MAX_TURN_CHARS] + " ...(truncated)"
            lines.append(f"[{index}] {who}{tag}: {notice}")
            if body:
                lines.append(f"    answer: {body}")
        elif body:
            lines.append(f"[{index}] {who}{tag}: {body}")
        else:
            notice = " ".join(
                review_messages.render_turn_message(None, None, locale, status).split()
            )
            if len(notice) > _REVIEW_CONVERSATION_MAX_TURN_CHARS:
                notice = notice[:_REVIEW_CONVERSATION_MAX_TURN_CHARS] + " ...(truncated)"
            lines.append(f"[{index}] {who}{tag}: {notice}")
        # The causes of a failed apply are DIAGNOSTIC data, not product copy --
        # handed over structured, the same way `last_error` below is, never folded into
        # the sentence above.
        turn_errors = turn.get("apply_errors")
        if isinstance(turn_errors, list) and turn_errors:
            lines.append(f"    apply_errors: {json.dumps(turn_errors, ensure_ascii=False)}")
    history = "\n".join(lines) or "(empty - the message above is the first turn)"

    last_error = brief.get("last_error")
    held = brief.get("held_test_operations") or []
    extra = ""
    if last_error:
        extra += f"last_error: {json.dumps(last_error, ensure_ascii=False)}\n"
    if held:
        extra += f"held_test_operations: {len(held)} (submitted earlier, not applied)\n"

    write_plan_section = (
        _build_write_plan_section(
            group_id=group_id, merge_id=merge_id, raw_token=raw_token,
            api_base_url=api_base_url, allow_test_edits=allow_test_edits,
            locale=locale,
        )
        if write_requested_by_human else ""
    )
    write_note = (
        "The reviewer asked for the change to be applied, so this turn MAY also submit one "
        "anchored write "
        "plan through the section below. Answer first; the plan is optional and is applied "
        "by the server, never by you.\n"
        if write_requested_by_human else
        "This turn changes nothing. You have read-only source tools and no write channel: "
        "your entire output is your final message.\n"
    )

    return (
        terminal_prompt.prepare("## Document information\n"
        "---\n"
        f"project: {project_id}\n"
        + (f"group: {group_id}\n" if group_id else "owner: branch_merge (project-scoped, no group)\n")
        + "type: merge_review_conversation\n"
        f"merge_id: {merge_id}\n\n"
        "## Merge review conversation - your task\n"
        "---\n"
        "A human reviewer is at the merge approval screen, reading a frozen commit "
        "candidate, and has just sent you the message in the section above. Answer it.\n"
        "This is NOT a conflict-resolution job. The conflicts were resolved before this "
        "review opened, there is nothing left to resolve, and a resolution submitted from a "
        "conversation turn is refused (409 review_conversation_cannot_resolve) precisely "
        "because it would re-freeze the candidate the reviewer is reading and throw your own "
        "answer away with it.\n"
        "Read '## Conversation so far' BEFORE you answer. The new message is almost always a "
        "follow-up to it - \"what was the problem this time?\" points at the turns above, not "
        "at the current state of the working tree - and answering a question about an earlier "
        "failure with a fresh report of `git status` is the exact behaviour this screen was "
        "rejected for. Never ask the reviewer to repeat something that is already in that "
        "section.\n"
        "Use the read/grep/glob/diff/log/show tools when the answer needs evidence: the "
        "candidate below names both commits and every path the merge would carry, so you can "
        "read either side and say what actually changed.\n"
        "Answer in the language the reviewer wrote in. If you do not know, say so plainly and "
        "say what you would need to find out - that is an answer; a confident guess is not.\n"
        + write_note
        + "\n"
        + write_plan_section
        + "## Review candidate\n"
        "---\n"
        f"review_state: {brief.get('review_state')}\n"
        f"base_head: {brief.get('base_head')}\n"
        f"merge_head: {brief.get('merge_head')}\n"
        f"resolved_by: {brief.get('resolver_provider') or '(unknown)'}\n"
        + extra
        + f"changed paths ({len(changes)}):\n"
        f"{changed_lines}\n\n"
        "## Conversation so far\n"
        "---\n"
        "Oldest first. 'reviewer' is the human at the approval screen; 'you (AI)' is an "
        "earlier turn of this same conversation, possibly by another provider. A [tag] is "
        "that turn's outcome. The reviewer's newest message is NOT repeated here - it is the "
        "one at the top of this prompt.\n"
        f"{history}\n", kind='merge_review', locale=locale)
    )


def _load_current_revision_review(doc: dict) -> Optional[dict]:
    """Return the latest review only when it targets the document's current revision."""
    from flowgate.workspace.document.repository import document_reviews as db_reviews

    row = db_reviews.get_latest_by_doc(doc.get("doc_id", ""))
    if row is None:
        return None
    current_revision = int(doc.get("revision_no") or 0)
    if int(row.get("revision_no") or 0) != current_revision:
        return None
    raw_findings = row.get("findings")
    findings: list = []
    if isinstance(raw_findings, str):
        try:
            parsed = json.loads(raw_findings)
            if isinstance(parsed, list):
                findings = parsed
        except (TypeError, ValueError):
            findings = []
    elif isinstance(raw_findings, list):
        findings = raw_findings
    return {
        "revision_no": current_revision,
        "verdict": row.get("verdict"),
        "findings": findings,
        "comment": row.get("comment"),
        "reviewed_at": row.get("reviewed_at"),
    }
