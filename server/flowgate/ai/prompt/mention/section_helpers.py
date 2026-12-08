"""Shared pieces of the worker mentions: the section format, the API base, the remote source CRUD lines and the help index.

Moved out of ``service`` unchanged; ``service`` still exports every name defined here.
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.account.settings.system import source_mode as source_mode_service
from flowgate.ai.prompt.blocks.blocks import documents as _documents_block
from flowgate.ai.prompt.blocks.blocks import source_tools as _source_tools_block

# Log records keep the logger name they had in ``service``.
logger = logging.getLogger("flowgate.ai.prompt.mention.service")


# Investigation-only document types — they produce findings/reports, never code.
# See the requirement: workers asked to produce an
# investigation document were implementing code on their own. The mention must
# state the scope boundary explicitly; implementation belongs in a T (work-instruction) doc.
_INVESTIGATION_ONLY_TYPES = {"N", "NR"}
# The "which step types may mutate source" constant used to live here as a second copy of
# remote_tool_service's, and the two had already drifted (this one lacked TSR). the design
# D-2 removes the duplicate: tool_registry.kind_for_step is now the only judge, and both
# this mention and the permission check ask it.


# ── API base path (including CONTEXT) ────────────────────────────────────────

def _api_base(base_url: str) -> str:
    """Remove the trailing slash from base_url."""
    return base_url.rstrip("/")


# ── Dry-run usage hint (dry-run, the earlier change) ──────────────────────────────
# Surfaced inside the POST block so a worker discovers it can validate a submission
# without creating a real document (the accident the requirement fixes). Kept to two lines.
_DRYRUN_HINT = (
    'Dry-run: add "dry_run": true to the body above to validate this submission '
    "(URL/token/fields/permissions) WITHOUT registering anything — nothing is created "
    "and the token is NOT consumed, so a successful dry-run can be followed by the real "
    "submission. Limited to a few attempts per token (HTTP 429 when exhausted)."
)


# ── Section helpers ───────────────────────────────────────────────────────────

def _section(header: str, body: str) -> str:
    """P005 §3-1 format: '## header\\n---\\nbody'."""
    return f"## {header}\n---\n{body}"


def _remote_source_crud_lines(
    base: str,
    raw_token: str,
    step_type: Optional[str],
    *,
    action_scope: str = "new",
    locale: str = "ko",
    kind: Optional[str] = None,
) -> list[str]:
    """Compatibility entry: ``prompt_blocks`` block ``source_tools.crud`` (the five 0349 mention lines)."""
    return _source_tools_block.source_tools_brief(
        base, raw_token, step_type, action_scope=action_scope, locale=locale, kind=kind
    )


def _remote_source_crud_section(
    base: str,
    raw_token: str,
    step_type: Optional[str],
    locale: str = "ko",
    *,
    action_scope: str = "new",
    kind: Optional[str] = None,
) -> str:
    """``_remote_source_crud_lines`` as a mention section.

    The header stays "Remote project source CRUD": changing the title at the same time as
    the body would mix two causes into every regression failure ([notes]).

    ``locale`` stays positional-or-keyword: the chat mention pins it positionally
    (invoke_mention_service._chat_lookup_sections passes "en", because that mention is
    English-only by design) while every other caller passes it by keyword alongside
    ``action_scope``. Both spellings must keep working — 0349 introduced ``action_scope``
    and 0355 introduced the locale argument on separate branches, and only the merge sees
    both call shapes at once.

    ``kind``: passed straight through to ``_remote_source_crud_lines``.
    A chat (CH) caller that already knows its token's real ``read``/``read_write``
    capability (from the just-issued token's ``source_access``) passes it here so the
    mention advertises exactly that, not the generic chat default ``kind_for_step``
    would otherwise compute (always ``read``, blind to the per-user setting). ``None``
    keeps every other caller's existing behaviour (kind judged from step type).
    """
    lines = _remote_source_crud_lines(
        base, raw_token, step_type, action_scope=action_scope, locale=locale, kind=kind
    )
    if not lines:
        return ""
    return _section("Remote project source CRUD", "\n".join(lines))


def _include_remote_source_crud(project: str) -> bool:
    try:
        return source_mode_service.include_remote_api_section(project)
    except Exception:
        logger.warning("source mode resolution failed; falling back to remote mode", exc_info=True)
        return True


# 0064 T-B1e: the unread-body rules and the bounded document reads now live in the prompt block registry
# (prompt_blocks/blocks/documents.py). The names stay importable from here.
BODY_UNREADABLE_RULES = _documents_block.BODY_UNREADABLE_RULES
BODY_UNREADABLE_ANSWER_REFERENCE = _documents_block.BODY_UNREADABLE_ANSWER_REFERENCE


def _document_lookup_lines(
    base: str,
    raw_token: str,
    *,
    project: str = "",
    doc_id: str = "",
) -> list[str]:
    """Compatibility entry: ``prompt_blocks`` block ``documents.lookup``."""
    return _documents_block.document_lookup_brief(base, raw_token, project=project, doc_id=doc_id)


# ── Central help-index block (set 3 — L-0005) ────────────────
# Every worker mention carries this block exactly once, right below the identity
# header and the unmanned/no-choices guide block. It replaces the per-section
# bodies that moved behind help items: what the worker loses inline, it regains
# through the index this block teaches. Wording is pinned by L-0005 §2-10; the
# section header is the one worker-facing header that localizes (per-language "Help")
# because L-0005 fixed it per locale. `{name}` is a literal placeholder shown to
# the worker, never str.format-expanded.
_HELP_INDEX_HEADER: dict[str, str] = {"ko": "도움말", "ja": "ヘルプ", "en": "Help"}

_HELP_INDEX_TEXT: dict[str, str] = {
    "ko": (
        "첫 행동으로 GET {base}/help 를 호출해 도움말 목차를 받으세요.\n"
        "목차의 항목 중 필요한 것을 GET {base}/help/items/{{name}} 으로 골라 받습니다.\n"
        "한 번에 모두 받으려면 GET {base}/help?detail=true 를 쓰세요.\n"
        "문서 첨부파일 목록·읽기·복사 방법은 별도 도구가 아니라 도움말 항목에 있습니다: "
        "GET {base}/help/items/attachments/read\n"
        "Authorization: Bearer {token}"
    ),
    "ja": (
        "最初の行動として GET {base}/help を呼び出し、ヘルプ目次を取得してください。\n"
        "目次から必要な項目を GET {base}/help/items/{{name}} で選んで取得します。\n"
        "表示可能な全項目を一度に取得するには GET {base}/help?detail=true を使ってください。\n"
        "文書添付ファイルの一覧・読み取り・コピー方法は専用ツールではなくヘルプ項目にあります: "
        "GET {base}/help/items/attachments/read\n"
        "Authorization: Bearer {token}"
    ),
    "en": (
        "As your first action, call GET {base}/help to receive the help index.\n"
        "Choose what you need from the index with GET {base}/help/items/{{name}}.\n"
        "To receive all visible items at once, use GET {base}/help?detail=true.\n"
        "Document attachment list/read/copy is not a separate tool — it is in the help item: "
        "GET {base}/help/items/attachments/read\n"
        "Authorization: Bearer {token}"
    ),
}


def _help_index_section(base: str, raw_token: str, locale: str = "ko", *, kind="new") -> str:
    from flowgate.ai.prompt.blocks.compose import guidance
    from flowgate.ai.prompt.blocks.blocks.cards import graph_state_read
    return guidance(base, raw_token, kind=kind) + "\n\n" + graph_state_read(base)
