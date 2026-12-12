"""Remote tool steps 6 and 7: response envelope, error texts, op logging and the completion ment.

Split out of ``remote_tool``; ``remote_tool`` re-exports every name defined here.
"""
from __future__ import annotations

import re
from typing import Optional

from flowgate.ai.source.repository import remote_tool_op_log as db_oplog
from flowgate.infra.db.connection import now_iso
from flowgate.workspace.project.templates import provision as template_provision
from flowgate.ai.source.tools.remote_tool_auth import _worker_token_for_grant
from flowgate.ai.source.tools.remote_tool_common import (
    ERROR_CODE_BY_STATUS,
    RESULT_BY_STATUS,
    _OpError,
)


# ── Envelope / logging / continuation ─────────────────────────────────────────

def _envelope(
    ok: bool,
    op: str,
    *,
    extra: Optional[dict] = None,
    error: Optional[dict] = None,
    continuation: Optional[dict] = None,
) -> dict:
    """common response envelope."""
    env: dict = {"ok": ok, "op": op, "server_ts": now_iso()}
    if error is not None:
        env["error"] = error
    if continuation is not None:
        env["continuation"] = continuation
    if extra:
        env.update(extra)
    return env


# Generic per-status envelope text, one set per worker display locale
# (the earlier implementation: this dict used to carry only Korean text regardless of the worker's
# requested locale — the 7 status codes below were always rendered in Korean even
# when the calling worker's continuation_locale was ja/en).
_ERROR_MESSAGES = {
    "ko": {
        401: "토큰이 없거나 유효하지 않습니다.",
        403: "해당 작업을 수행할 권한이 없습니다.",
        404: "대상 경로를 찾을 수 없습니다.",
        409: "대상 파일이 이미 존재합니다 (mode=create).",
        413: "요청 또는 대상 크기가 허용치를 초과했습니다.",
        422: "요청 형식이 올바르지 않습니다.",
        503: "서버가 일시적으로 요청을 처리할 수 없습니다.",
    },
    "en": {
        401: "The token is missing or invalid.",
        403: "You do not have permission to perform this operation.",
        404: "The target path could not be found.",
        409: "The target file already exists (mode=create).",
        413: "The request or target size exceeds the allowed limit.",
        422: "The request format is invalid.",
        503: "The server is temporarily unable to process the request.",
    },
    "ja": {
        401: "トークンが存在しないか無効です。",
        403: "この操作を行う権限がありません。",
        404: "対象のパスが見つかりません。",
        409: "対象のファイルは既に存在します (mode=create)。",
        413: "リクエストまたは対象のサイズが許容範囲を超えています。",
        422: "リクエストの形式が正しくありません。",
        503: "サーバーが一時的にリクエストを処理できません。",
    },
}


_CUSTOM_ERROR_MESSAGES = {
    # : permission/lock failures went out as a 503 "the server cannot handle the
    # request temporarily". The AI believed "temporarily", knocked three more times, and it was
    # never going to work. What a retry can fix and what it cannot must give different answers.
    "path_locked": {
        "ko": "읽기 전용이거나 다른 프로세스가 잡고 있어 지울 수 없습니다. 재시도해도 같은 결과입니다 — 잠금을 푼 뒤 다시 요청하세요.",
        "en": "The path is read-only or held by another process and cannot be deleted. Retrying will not help — release the lock first.",
        "ja": "読み取り専用か他のプロセスが掴んでいるため削除できません。再試行しても同じ結果です — ロックを解除してから再度要求してください。",
    },
    "not_tool_artifact": {
        "ko": "재귀 삭제는 도구가 남긴 흔적에만 허용됩니다. '{path}' 는 작업 산출물로 판정되므로 파일 단위로 지우세요.",
        "en": "Recursive delete is allowed only for tool-generated artifacts. '{path}' is judged real work — delete it file by file.",
        "ja": "再帰削除はツールが残した痕跡にのみ許可されます。'{path}' は作業成果物と判定されるため、ファイル単位で削除してください。",
    },
    # v02gui 0015 T5 -- write/patch content guards.
    "base_changed": {
        "ko": "읽은 뒤 파일이 바뀌었습니다(base_sha256 불일치). 다시 read해서 최신 내용 기준으로 수정하세요.",
        "en": "The file changed after you read it (base_sha256 mismatch). Read it again and edit from the current content.",
        "ja": "読み取り後にファイルが変更されました(base_sha256 不一致)。再度 read して最新の内容から編集してください。",
    },
    "masked_substitution_suspect": {
        "ko": "원문 값이 '***'로 바뀐 줄이 있어 거부했습니다(줄 {lines}). 마스킹된 read 결과를 되쓴 것일 수 있습니다. 원문을 바꾸지 않는 patch로 고치고, 정말 의도한 치환이면 allow_mask_substitution=true와 reason을 보내세요.",
        "en": "Refused: line(s) {lines} replace original text with '***', which looks like a masked read written back. Edit with a patch that leaves the original intact; if the substitution is intended, send allow_mask_substitution=true with a reason.",
        "ja": "原文の値が '***' に置き換わった行があるため拒否しました(行 {lines})。マスクされた read 結果を書き戻した可能性があります。原文を変えない patch で直し、本当に意図した置換なら allow_mask_substitution=true と reason を送ってください。",
    },
    "replacement_char_introduced": {
        "ko": "디스크에 없던 U+FFFD(대체 문자)가 새로 들어간 줄이 있어 거부했습니다(줄 {lines}). 디코딩이 바꾼 read 결과를 되쓰면 원래 바이트가 사라집니다. 의도한 문자라면 allow_replacement_char=true와 reason을 보내세요.",
        "en": "Refused: line(s) {lines} add U+FFFD replacement characters that are not on disk. Writing back a read whose decoding replaced bytes destroys the original bytes. If intended, send allow_replacement_char=true with a reason.",
        "ja": "ディスクになかった U+FFFD(置換文字)が新たに入った行があるため拒否しました(行 {lines})。デコードで置換された read 結果を書き戻すと元のバイトが失われます。意図した文字なら allow_replacement_char=true と reason を送ってください。",
    },
    "override_reason_required": {
        "ko": "allow_mask_substitution 또는 allow_replacement_char를 쓰려면 비어 있지 않은 reason이 필요합니다.",
        "en": "allow_mask_substitution or allow_replacement_char requires a non-empty reason.",
        "ja": "allow_mask_substitution または allow_replacement_char を使うには空でない reason が必要です。",
    },
    "no_op_edit": {
        "ko": "old_string과 new_string이 동일합니다.",
        "en": "old_string and new_string must be different.",
        "ja": "old_string と new_string は異なる値にしてください。",
    },
    "no_match": {
        "ko": "old_string과 일치하는 내용을 찾지 못했습니다 (0건).",
        "en": "No content matching old_string was found (0 matches).",
        "ja": "old_string に一致する内容が見つかりませんでした (0件)。",
    },
    "multiple_matches": {
        "ko": "old_string이 {match_count}곳에서 일치합니다. 앞뒤 문맥을 포함해 유일하게 만들거나 replace_all=true를 지정하세요.",
        "en": "old_string matches {match_count} locations. Include surrounding context to make it unique, or set replace_all=true.",
        "ja": "old_string は {match_count} 箇所に一致します。前後の文脈を含めて一意にするか、replace_all=true を指定してください。",
    },
}

_CONTINUATION_MESSAGES = {
    "ko": {
        "with_report": "작업을 완료했습니다. 변경 내용을 레포트({report_doc_id})에 이어 정리해 제출을 계속해 주세요.",
        "without_report": "작업을 완료했습니다. 변경 내용을 작업 레포트(TR)로 정리해 제출을 이어가 주세요.",
    },
    "en": {
        "with_report": "The operation is complete. Continue by documenting and submitting the changes in report {report_doc_id}.",
        "without_report": "The operation is complete. Continue by documenting and submitting the changes in a task report (TR).",
    },
    "ja": {
        "with_report": "作業が完了しました。変更内容をレポート({report_doc_id})にまとめ、提出を続けてください。",
        "without_report": "作業が完了しました。変更内容を作業レポート(TR)にまとめ、提出を続けてください。",
    },
}


def _locale_for_grant(grant: Optional[dict]) -> str:
    """Worker display locale for a resolved grant, or the ko fallback.

    Mirrors mention_service's continuation_locale convention: a worker grant is
    backed by an inbox token carrying `continuation_locale` (set from the
    unmanned chain's chosen locale, the regression), so the error envelope
    should match the same language the worker's mentions are already in. A
    grant with no backing token (legacy / non-worker grant, or auth failure
    where `grant` is None) has no locale signal, so it falls back to ko —
    unchanged prior behavior.
    """
    if grant is None:
        return template_provision.FALLBACK_LOCALE
    token_rec = _worker_token_for_grant(grant)
    if not token_rec:
        return template_provision.FALLBACK_LOCALE
    return template_provision.normalize_locale(token_rec.get("continuation_locale"))


def _fail_envelope(op: str, status: int, locale: str = "ko") -> dict:
    code = ERROR_CODE_BY_STATUS[status]
    messages = _ERROR_MESSAGES.get(locale) or _ERROR_MESSAGES[template_provision.FALLBACK_LOCALE]
    return _envelope(
        False,
        op,
        error={"code": code, "message": messages.get(status, code)},
    )


def _op_error_message(exc: _OpError, locale: str) -> str:
    from flowgate.flow.graph.http.graph_messages import SOURCE_MESSAGES
    source_code = (exc.details or {}).get("code")
    if source_code in SOURCE_MESSAGES:
        return SOURCE_MESSAGES[source_code].get(locale) or SOURCE_MESSAGES[source_code]["ko"]
    code = ERROR_CODE_BY_STATUS[exc.status]
    messages = _ERROR_MESSAGES.get(locale) or _ERROR_MESSAGES[template_provision.FALLBACK_LOCALE]
    reason = (exc.details or {}).get("reason")
    custom = _CUSTOM_ERROR_MESSAGES.get(reason, {}).get(locale)
    if custom:
        return custom.format(**(exc.details or {}))
    if exc.message and (locale == "ko" or not re.search(r"[가-힣]", exc.message)):
        return exc.message
    return messages.get(exc.status, code)


def _log_targets(op: str, body: dict) -> tuple[Optional[str], Optional[str]]:
    """(target_path, target_pattern) for op_log (DB0007 §6)."""
    path = body.get("path") if isinstance(body.get("path"), str) else None
    if op == "move":
        return tuple(body.get(key) if isinstance(body.get(key), str) else None
                     for key in ("source_path", "target_path"))
    if op == "grep":
        pattern = body.get("glob") if isinstance(body.get("glob"), str) else None
    elif op == "glob":
        pattern = body.get("pattern") if isinstance(body.get("pattern"), str) else None
    else:
        pattern = None
    return path, pattern


def _log(
    grant: dict,
    op: str,
    target_path: Optional[str],
    target_pattern: Optional[str],
    *,
    status: int,
    bytes_processed: Optional[int] = None,
) -> None:
    """⑥ — record one op_log row (every attempt after authentication passes). Never raises."""
    if status == 200:
        result, error_code = "success", None
    else:
        result = RESULT_BY_STATUS[status]
        error_code = ERROR_CODE_BY_STATUS[status]
    try:
        db_oplog.insert(
            grant_id=grant["grant_id"],
            op=op,
            result=result,
            error_code=error_code,
            target_path=target_path,
            target_pattern=target_pattern,
            bytes_processed=bytes_processed,
        )
    except Exception:
        # A history-write failure must not block the user response (best-effort, the earlier implementation).
        pass


def _continuation(grant: dict, locale: str = "ko") -> dict:
    """⑦ — locale-safe completion ment for mutation success."""
    report_doc_id = grant.get("report_doc_id")
    copy = _CONTINUATION_MESSAGES.get(locale) or _CONTINUATION_MESSAGES["ko"]
    key = "with_report" if report_doc_id else "without_report"
    ment = copy[key].format(report_doc_id=report_doc_id)
    return {"ment": ment, "report_doc_id": report_doc_id, "next_action": "write_report"}
