from __future__ import annotations

import logging
from typing import NamedTuple, Optional

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository import documents as db_documents
from flowgate.workspace.document.repository import templates as db_templates
from flowgate.workspace.document.core.constants import WORK_PLAN_TYPE
from flowgate.ai.providers import engine_recipe as engine_recipe_service
from flowgate.ai.source.tools import remote_tool as remote_tool_service
from flowgate.delivery.verify.runs import command as test_command_service
from flowgate.ai.source.tools import registry as tool_registry
from flowgate.delivery.report.commit import scope as tr_scope_service
from flowgate.flow.workplan.plan import service as work_plan_service

from flowgate.interaction.help.legacy.cards_area import chat_content
from flowgate.ai.prompt.blocks.blocks import documents as _documents_block
from flowgate.shared import ai_run_ports, commit_style

_logger = logging.getLogger(__name__)
from flowgate.interaction.help.legacy.cards_area.locale import (FALLBACK_LOCALE, NOTICE_LINES, QUESTION_HELP_COPY, _AUTHORING_GUIDE_TITLES, _ITEM_NOTES, _TR_AUTHORING_GUIDE, _copy, normalize_locale)
from flowgate.interaction.help.legacy.compat.tree import (GROUP_DOCUMENTS_LIMIT, GROUP_DOCUMENTS_MORE_LIMIT, HelpSupplierError, INVESTIGATION_TYPES, MUTATING_TYPES)

# The TR self-check help item lives in ``self_check_content``. Every name this module used to define
# there is re-exported here, so ``flowgate.interaction.help.legacy.cards_area.content`` keeps its API.
from flowgate.interaction.help.legacy.cards_area.self_check_content import (  # noqa: F401
    SELF_CHECK_DRAFT_HTTP_OPERATIONS, SELF_CHECK_EXAMPLE, SELF_CHECK_GROUP_HTTP_OPERATIONS, SELF_CHECK_HTTP_BASE,
    SELF_CHECK_HTTP_OPERATIONS, SELF_CHECK_INVALID_EXAMPLE, SELF_CHECK_REQUEST_FIELDS, SELF_CHECK_RESULT_FIELDS,
    SELF_CHECK_SHARE_DEFAULT, SELF_CHECK_STATUSES, SELF_CHECK_TIMEOUT_DEFAULT, _LOCALE_INDEX, _SELF_CHECK_ATTEMPT_COPY,
    _SELF_CHECK_BASELINE_COPY, _SELF_CHECK_COPY, _SELF_CHECK_ERRORS, _SELF_CHECK_PARALLEL_COPY,
    _content_tr_self_check, _self_check_attempt,
)

def _content_notices(ctx: dict) -> dict:
    keys: list[str] = []
    if ctx["continuous"]:
        keys += ["continuous_unattended", "continuous_no_stop", "continuous_autonomous"]
    else:
        keys.append("interactive_query_without_choice")
    if ctx.get("action_scope") == "review":
        keys.append("review_no_modify")
    if ctx.get("doc_type") in INVESTIGATION_TYPES:
        keys.append("investigation_only")
    if ctx.get("doc_type") in MUTATING_TYPES:
        keys.append("assigned_scope_only")
    # A key requested by two conditions still prints once.
    ordered = list(dict.fromkeys(keys))
    lines = [_copy(NOTICE_LINES, ctx["locale"], key) for key in ordered]
    if ctx.get("doc_type") == "TR":
        lines.append({
            "ko": "TR에서는 test code/fixture/mock을 작성하고 접근 가능한 환경에서 self-check할 수 있습니다. 공식 시험 PASS와 gate는 TS/TSR 단계가 담당합니다.",
            "en": "TR may create test code, fixtures, and mocks and run available self-checks. Formal PASS and the test gate belong to TS/TSR.",
            "ja": "TRではテストコード・fixture・mockを作成し、利用可能な環境でself-checkできます。正式なPASSとgateはTS/TSRが担当します。",
        }.get(ctx["locale"], ""))
    from flowgate.workspace.question import policy as question_policy
    token = ctx.get("token_rec") or {}
    policy = question_policy.block(question_policy.text(
        token.get("issued_to"), ctx.get("group_id"), card=ctx.get("action_scope") != "chat"))
    if policy:
        lines.append(policy)
    return {"lines": lines}


ANSWERS_HELP_COPY: dict[str, dict[str, str]] = {
    "ko": {
        "summary": "답변 조회 = GET /document/{doc_id}의 answers (id, doc_id, Q, A).",
        "note": (
            "A=null은 미답변입니다. 답변을 지어내지 마십시오. 해당 문서의 answers만 반환하므로 "
            "triggered_by/target_id 참조 문서도 같은 경로로 조회하십시오. "
            "작업 토큰은 기존 문서 조회 권한을 사용하며 /q 아래 GET은 공식 작업자 조회 경로가 아닙니다."
        ),
    },
    "en": {
        "summary": "Read answers from GET /document/{doc_id}: answers (id, doc_id, Q, A).",
        "note": (
            "A=null means unanswered. Do not invent an answer. Only this document's answers are returned; "
            "read triggered_by/target_id reference documents through the same route. "
            "Worker tokens use existing document read permissions; GET under /q is not an official worker lookup route."
        ),
    },
    "ja": {
        "summary": "回答の参照 = GET /document/{doc_id} の answers (id, doc_id, Q, A)。",
        "note": (
            "A=null は未回答です。回答を作り上げないでください。この文書の answers のみを返すため、"
            "triggered_by/target_id の参照文書も同じ経路で取得してください。"
            "作業トークンは既存の文書閲覧権限を使います。/q 配下の GET は公式の作業者用参照経路ではありません。"
        ),
    },
}


def _answers_lookup(ctx: dict) -> dict:
    copy = ANSWERS_HELP_COPY[normalize_locale(ctx.get("locale"))]
    return {
        "method": "GET",
        "url": f"{ctx['base_url']}/document/{{doc_id}}",
        "field": "answers",
        **copy,
    }


def build_question_content(locale: str, ctx: Optional[dict] = None) -> dict:
    """The body of ``GET /help/question`` and of the ``question`` help item."""
    copy = QUESTION_HELP_COPY[normalize_locale(locale)]
    titles = copy["titles"]
    bodies = copy["bodies"]
    # With a token context (GET /help/question, the `question` help item) the user's
    # question policy rides along.
    policy = _question_policy_block(ctx) if ctx else ""
    # The transport rule left the ordinary Clarification guide; the worker reads it
    # here (leaf `question/register`) when it actually registers a Q.
    from flowgate.ai.invoke import text_guard as ai_text_guard  # noqa: PLC0415
    return {
        **({"question_policy": policy} if policy else {}),
        "note": copy["note"],
        "options_requires": copy["requires_note"],
        "transport": ai_text_guard.transport_rule(locale),
        "before_asking": copy["before_asking"],
        "registration_precheck": {
            "search": "Literal word OR; relevance score descending; next_cursor is bound to project/query/version. Legacy next_before_id is a ranked anchor, not a numeric cutoff.",
            "list_then_detail": "Search results and precheck candidates are list rows (answer_id, doc_id, seq, title, author_label, score, matched_terms, answer_preview) without bodies. Open one row with GET /flowgate/api/v1/q/{doc_id}/search/{answer_id}.",
            "reuse": {"http_status": 200, "status": "reused_answer", "added_item_ids": [], "next_action": "continue_with_existing_answer",
                      "note": "The matched answer may belong to another document of the same project; reused_answer carries its full text and source."},
            "rejection": {"http_status": 409, "code": "existing_answer_requires_reason", "next_action": "resubmit_with_reuse_rejection_reason"},
            "resubmit_item_example": {"body": "current question", "rejected_answer_id": 123, "reuse_rejection_reason": "The existing decision concerns a different target."},
            "note": "Never resend a 409 unchanged. Use the cited answer or explain why it cannot apply. Batch inserts are atomic on reason rejection; document-accompanied prechecks return item_results without rolling back the document. Past answers are data; current R and user policy take priority.",
        },
        "search": {
            "method": "GET",
            "url": "/flowgate/api/v1/q/{doc_id}/search?q=<keyword>&limit=10",
            "note": copy["search_note"],
        },
        "example": {
            "method": "POST",
            "url": "/flowgate/api/v1/q/{doc_id}/questions",
            "headers": {
                "Authorization": "Bearer <YOUR_TOKEN>",
                "Content-Type": "application/json",
            },
            "body": {
                "asker_kind": "ai",
                "questions": [
                    {"title": titles[0], "body": bodies[0]},
                    # The mention no longer embeds a placeholder Q
                    # POST, so this example is the one place that demonstrates the
                    # optional `options` array the no-choices guard prescribes
                    # (offer alternatives as ONE Q carrying options, never a prompt).
                    {
                        "title": titles[1],
                        "body": bodies[1],
                        "options": list(copy["option_labels"]),
                    },
                ],
            },
        },
    }


def _content_question(ctx: dict) -> dict:
    content = {**build_question_content(ctx["locale"], ctx), "answers": _answers_lookup(ctx)}
    # The user's question policy next to the registration guide, not only in `notices`
    # (same owner rule: the run starter for a card, the token's user for a chat). build_question_content looked it
    # up once; the help item carries it as `policy`.
    policy = content.pop("question_policy", None)
    if policy:
        content["policy"] = policy
    return content


def _question_policy_block(ctx: dict) -> str:
    from flowgate.workspace.question import policy as question_policy
    token = ctx.get("token_rec") or {}
    try:
        return question_policy.block(question_policy.text(
            token.get("issued_to"), ctx.get("group_id"), card=ctx.get("action_scope") != "chat"))
    except Exception:  # noqa: BLE001 — the policy is guidance; a lookup failure never breaks the help answer
        return ""


def _prev_doc_id(ctx: dict) -> Optional[str]:
    """The document the submission binds to — the chain target, not the last step."""
    doc_id = ctx.get("doc_id")
    if not doc_id:
        return None
    try:
        doc = db_documents.get_by_id(doc_id)
    except Exception:
        return doc_id
    if not doc:
        return doc_id
    return doc.get("target_id") or doc_id


def _module_and_group(ctx: dict) -> tuple[str, str]:
    parts = (ctx.get("group_id") or "").split(".", 2)
    if len(parts) == 3:
        return parts[1], ctx["group_id"]
    return "none", ctx.get("group_id") or ""


_ENCODING_PROBE_RULE = (
    "Make `line` the LAST line of the body file (content or doc_path), exactly as given. "
    "FlowGate checks it and removes it before saving. Intact = the path carried every "
    "Unicode character, so no corruption check runs on the body: any text in any language "
    "is fine, '??' included. Damaged = refused with the cause, even with "
    "force_encoding_reason; fix the transport, not the text: write the body to a UTF-8 file "
    "and post it with a script that reads the file and sends ASCII-only JSON (e.g. Python "
    "json.dumps defaults). Never put the body on a command line or through a console pipe, "
    "redirect, Set-Content or Out-File. If you send body_chars/body_sha256, compute them "
    "from that same file, probe line included."
)


def _encoding_probe_for(ctx: dict) -> Optional[str]:
    from flowgate.ai.source import encoding_probe

    token_rec = ctx.get("token_rec") or {}
    if ctx.get("principal_kind") != "worker" or not token_rec.get("token_id"):
        return None
    return encoding_probe.probe_for(str(token_rec["token_id"]))


def _styled_commit_message(on_edit: bool) -> str:
    """The commit_message placeholder of a project with a style (``commit_message_style`` of the same answer)."""
    return ("<The commit message of this TR's approval, written in this project's style: see `commit_message_style`."
            + (" Omit only to retain a valid saved message; otherwise 422 invalid_commit_message.>" if on_edit else
               " Missing, empty or overlong messages are rejected with 422 before registration.>"))


def _content_submit(ctx: dict) -> dict:
    base = ctx["base_url"]
    scope = ctx.get("action_scope")
    doc_id = ctx.get("doc_id")
    headers = {"Authorization": "Bearer <YOUR_TOKEN>", "Content-Type": "application/json"}
    dry_run = _copy(_ITEM_NOTES, ctx["locale"], "submit_dry_run")

    encoding_guard = _copy(_ITEM_NOTES, ctx["locale"], "submit_encoding_guard")

    if scope == "review":
        review_dry_run = _copy(_ITEM_NOTES, ctx["locale"], "submit_review_dry_run")
        return {
            "action_scope": scope,
            "method": "POST",
            "url": f"{base}/inbox",
            "headers": headers,
            "body": {
                "action": "review",
                "project": ctx.get("project"),
                "doc_id": doc_id,
                "verdict": "pass | issues | hold",
                "findings": [{"locus": "<where in the doc>", "note": "<what is wrong / to improve>"}],
                "comment": "<optional overall comment>",
                "body_sha256": "<optional: sha256 hex of comment, UTF-8 bytes>",
                "body_chars": "<optional: character count of comment>",
                "force_encoding_reason": "<optional: only if a genuinely-flagged comment must go through anyway>",
            },
            # A long Korean overall comment survives a file far better
            # than a command line, so the verdict may travel the same way a document does.
            "source_choice": (
                "verdict/findings/comment may travel inline (as above) or in a file. For the "
                "file form send `doc_path` instead — an absolute path inside this token's "
                "scratch directory holding a JSON object with those same keys. Sending both "
                "`doc_path` and `content` is rejected."
            ),
            "verdict_guide": {
                "pass": "meets requirements, no blocking issues",
                "issues": "defects found; list each one in findings (locus + note)",
                "hold": "cannot decide yet (missing context / blocked)",
            },
            "dry_run": review_dry_run,
            "encoding_guard": encoding_guard,
        }

    if scope == "workflow_decide":
        return {
            "action_scope": scope,
            "method": "POST",
            "url": f"{base}/workflow/decide",
            "headers": headers,
            "body": {
                "doc_id": doc_id,
                "doc_class": "R",
                "sequence": [{"id": 1, "type": "<TYPE_CODE>", "label": "<STEP_LABEL>"}],
                # A corrupted step label is rejected here now (it used
                # to be silently replaced by the type name), so this path needs the same
                # escape hatch as the others.
                "force_encoding_reason": "<optional: only if a genuinely-flagged label must go through anyway>",
            },
            "encoding_guard": encoding_guard,
        }

    if scope == "workflow_sequence_edit":
        return {
            "action_scope": scope,
            "method": "PATCH",
            "url": f"{base}/workflow/sequence",
            "headers": headers,
            "body": {
                "doc_id": doc_id,
                "items": [{
                    # An existing row sent back keeps its item_id; a
                    # new row has none. Protected rows are recognised by this id only.
                    "item_id": "<EXISTING_ROW_ITEM_ID_OR_OMIT_FOR_NEW_ROW>",
                    "type": "<TYPE_CODE>",
                    "label": "<STEP_LABEL>",
                    "note": "<UNCHANGED_NOTE_OR_EMPTY>",
                    "source_doc_id": None,
                    "source_revision_no": None,
                    # Omitting both provider keys keeps whatever is
                    # stored on the row; an explicit null is what clears it.
                    "provider_id": "<UNCHANGED_PROVIDER_ID_OR_NULL>",
                    "provider_display_name": None,
                }],
                "force_encoding_reason": "<optional: only if a genuinely-flagged label must go through anyway>",
            },
            "encoding_guard": encoding_guard,
            "guidance": _copy(
                _ITEM_NOTES, ctx["locale"], "submit_workflow_sequence_edit"
            ),
        }

    module, group_name = _module_and_group(ctx)
    doc_type = ctx.get("doc_type") or "<Sequence undecided>"
    style = ai_run_ports.project_commit_style(ctx.get("project") or (ctx.get("token_rec") or {}).get("project"))
    if scope == "edit":
        body = {
            "action": "edit",
            "project": ctx.get("project"),
            "doc_id": doc_id,
            "edit_reason": "rejected | user_comment",
            "content": "<Complete revised document content>",
            "body_sha256": "<optional: sha256 hex of content, UTF-8 bytes>",
            "body_chars": "<optional: character count of content>",
            "force_encoding_reason": "<optional: only if a genuinely-flagged content must go through anyway>",
        }
        if str(doc_type).upper() == "TR":
            body["commit_message"] = _styled_commit_message(True) if style else "<TR edit: English (ASCII) single line, max 200 characters; type(scope): summary recommended. Omit only to retain a valid saved message; otherwise 422 invalid_commit_message.>"
    else:
        body = {
            "action": "new",
            "project": ctx.get("project"),
            "module": module,
            "group_name": group_name,
            "doc_type": doc_type,
            "prev_doc_id": _prev_doc_id(ctx),
            "title": "<Fill this in>",
            "content": "<Fill this in>",
            "body_sha256": "<optional: sha256 hex of content, UTF-8 bytes>",
            "body_chars": "<optional: character count of content>",
            "force_encoding_reason": "<optional: only if a genuinely-flagged content must go through anyway>",
        }
        if str(doc_type).upper() in tool_registry.SOURCE_WRITE_STEP_TYPES:
            body["content"] = "<Fill this in>\n\n" + tr_scope_service.tr_section_placeholder(ctx["locale"])
            if str(doc_type).upper() == "TR":
                body["commit_message"] = _styled_commit_message(False) if style else (
                    "<This TR's own approval commit subject, used verbatim. Conventional "
                    "commit format: type(scope): summary — e.g. "
                    "'fix(git): preserve finalized commit subject' or "
                    "'feat(workflow): add TR commit point'. Must be one line of plain English (ASCII) "
                    "(at most 200 characters). Recommended format: type(scope): summary; "
                    "any non-empty ASCII single line is accepted. Missing, empty, non-ASCII, "
                    "multi-line or overlong messages are rejected with 422 before registration.>"
                )

    is_work_plan = str(doc_type).upper() == WORK_PLAN_TYPE
    if is_work_plan:
        body["content"] = "<Canonical work-plan JSON>"

    payload = {
        "action_scope": scope or "new",
        "method": "POST",
        "url": f"{base}/inbox",
        "headers": headers,
        "body": body,
        "source_choice": (
            "Send exactly one of `content` and `doc_path`. `doc_path` must be an absolute "
            "path inside this token's scratch directory."
        ),
        "dry_run": dry_run,
        "encoding_guard": encoding_guard,
    }
    if style and "commit_message" in body:
        payload["commit_message_style"] = commit_style.section(style, ctx["locale"])
    probe = _encoding_probe_for(ctx)
    if probe and not is_work_plan:
        payload["encoding_probe"] = {"line": probe, "rule": _ENCODING_PROBE_RULE}
    if is_work_plan:
        payload["retirement"] = {
            "new_cards": False, "deployment": False,
            "guidance": "WP is retained for existing card attempts and historical documents only. Place new work cards through chat.",
        }
        payload["content_format"] = {
            "format": "canonical_json",
            "template_url": f"{base}/help/items/design_template/{WORK_PLAN_TYPE}",
            "guidance": _copy(_ITEM_NOTES, ctx["locale"], "submit_work_plan"),
        }
    if str(doc_type).upper() in tool_registry.SOURCE_WRITE_STEP_TYPES and scope != "edit":
        payload["changed_files_required"] = True
    return payload


def _content_test_commands(ctx: dict) -> dict:
    project = ctx.get("project") or ""
    try:
        block = test_command_service.build_verified_commands_block(project) if project else ""
        # The engine-recipe
        # guidance the TS mention used to inline now rides in
        # this item, so the first help call still teaches the registry (L §2-7).
        engine_recipes = engine_recipe_service.build_engine_recipes_block(ctx["base_url"])
    except Exception as exc:
        raise HelpSupplierError("verified test command lookup failed") from exc
    return {
        "project": project,
        "host_os": test_command_service.current_os(),
        "shell": test_command_service.current_shell(),
        "has_commands": bool(block),
        "commands_block": block,
        "engine_recipes": engine_recipes,
    }


def _content_changed_files_format(ctx: dict) -> dict:
    locale = ctx["locale"]
    guide = tr_scope_service.tr_section_guide(locale)
    placeholder = tr_scope_service.tr_section_placeholder(locale)
    heading = placeholder.split("\n", 1)[0]
    return {
        "required": True,
        "heading": heading,
        "guide": guide,
        "placeholder": placeholder,
        "rule": _copy(_ITEM_NOTES, locale, "changed_files"),
        "example": (
            f"{heading}\n\n"
            "- server/flowgate/interaction/help/help_catalog.py\n"
            "- server/flowgate/interaction/help/routes.py\n"
        ),
        "empty_case": f"{heading}\n\n{tr_scope_service._spelling_none(locale)}\n",
    }


def _child_source_tool(child: str, ctx: dict) -> dict:
    base = ctx["base_url"]
    registry = ctx["registry"] or {"kind": "none"}
    return {
        "name": "source_tools",
        "child": child,
        "form": "content",
        "kind": registry["kind"],
        "content": tool_registry.build_tool_detail(child, ctx["locale"], base),
        "notes": tool_registry.detail_notes(child, ctx["locale"]),
    }


def _authoring_guide_body(type_code: str, locale: str) -> str:
    # Imported lazily: the mention builders own this copy, and importing them at
    # module scope would drag the whole mention assembly into every help request.
    from flowgate.ai.prompt.mention import service as mention_service

    if type_code == "T2":
        return {
            "ko": "TR2가 edit-spec으로 표현할 수 있는 소스 변경을 지시하는 Markdown 지시서를 작성합니다.",
            "en": "Write a Markdown instruction for source changes expressible as a TR2 edit-spec.",
            "ja": "TR2 の edit-spec で表現できるソース変更を Markdown で指示します.",
        }.get(locale, "TR2가 edit-spec으로 표현할 수 있는 소스 변경을 지시하는 Markdown 지시서를 작성합니다.")
    if type_code == "TR2":
        return {
            "ko": "본문은 Markdown이 아닌 canonical JSON(document.json)입니다. tr2_version=1, source_t2_doc_id, edit_spec의 termination/edits/deferred/gate를 제출하세요. source는 읽기 전용입니다. 직접 수정하지 말고 edit/create_file로 제안하세요. baseline_fingerprint는 서버가 계산합니다. ready_to_apply에는 edit가 한 건 이상 있어야 하고 gate.apply는 false입니다.",
            "en": "Submit canonical JSON (document.json), not Markdown: tr2_version=1, source_t2_doc_id, edit_spec with termination, edits, deferred, gate. Source is read-only; propose edit/create_file entries. The server computes baseline_fingerprint. ready_to_apply needs at least one edit; gate.apply must be false.",
            "ja": "本文は Markdown ではなく canonical JSON(document.json) です。tr2_version=1、source_t2_doc_id、termination/edits/deferred/gate を含む edit_spec を提出します。ソースは読み取り専用です。変更は edit/create_file で提案します。baseline_fingerprint はサーバーが計算します。ready_to_apply には一件以上の edit が必要で、gate.apply は false です。",
        }.get(locale, "TR2 canonical JSON(document.json): tr2_version=1, source_t2_doc_id, edit_spec; source read-only; gate.apply=false.")
    if type_code == "TS":
        return mention_service._ts_authoring_section(locale)
    if type_code in {"N", "T"}:
        return mention_service._nt_authoring_section(type_code, locale)
    if type_code == "TR":
        # TR owns implementation and test assets; the formal gate belongs to TS/TSR.
        return (_TR_AUTHORING_GUIDE.get(locale, _TR_AUTHORING_GUIDE[FALLBACK_LOCALE])
                + "\n" + {
                    "ko": "시험 코드·fixture·mock은 작성하고 가능한 self-check 결과를 보고합니다. TR 완료에 공식 시험 PASS나 승인형 Snapshot은 필요하지 않습니다. 공식 gate는 TS/TSR에서 확인합니다.",
                    "en": "Create test code, fixtures and mocks and report available self-checks. TR completion requires no formal PASS or approval-based Snapshot; TS/TSR owns the formal gate.",
                    "ja": "テストコード・fixture・mockを作成し、実施可能なself-checkを報告します。TR完了に正式PASSや承認型Snapshotは不要で、正式gateはTS/TSRで確認します。",
                }.get(locale, ""))
    raise ValueError(f"Unknown authoring guide type: {type_code}")


def _child_authoring_guide(child: str, ctx: dict) -> dict:
    locale = ctx["locale"]
    try:
        body = _authoring_guide_body(child, locale)
    except Exception as exc:
        raise HelpSupplierError(f"authoring guide build failed for {child}") from exc
    return {
        "name": "authoring_guide",
        "child": child,
        "form": "content",
        "content": {
            "type_code": child,
            "title": _copy(_AUTHORING_GUIDE_TITLES, locale, child),
            "body": body,
        },
    }

_CONTENT_SUPPLIERS = {
    "notices": _content_notices,
    "question": _content_question,
    "submit": _content_submit,
    "test_commands": _content_test_commands,
    "tr_self_check": _content_tr_self_check,
    "changed_files_format": _content_changed_files_format,
}

_CONTENT_SUPPLIERS.update({name: (lambda ctx, name=name: chat_content.content(name, ctx)) for name in ["chat_control","chat_recovery","chat_questions"]})
