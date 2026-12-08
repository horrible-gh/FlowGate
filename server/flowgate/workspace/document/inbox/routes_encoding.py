"""Text encoding guard of the inbound endpoint: the probe line and body fingerprint checks of a submission.

Split out of ``routes.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import hashlib
from typing import Optional

from fastapi.responses import JSONResponse

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.infra.db.connection import now_iso

from flowgate.workspace.document.inbox.routes_common import _fail


# ── Corrupted-body guard + body-fingerprint match (proposal 3+4, the earlier implementation) ──
# Runs at the real-registration sites (new/edit/review — always *before* the shared
# dry-run short-circuit, same the earlier implementation rule the other Step-5 guards already follow) so a
# rejection never reserves a doc number, consumes a token, or writes to disk.
#
# Two layers over the same text, either can reject:
#   1. fingerprint (proposal 4): if the sender attached body_sha256/body_chars for the
#      fingerprint_field, a mismatch rejects immediately — the question-mark heuristic
#      is skipped for that field once the fingerprint itself is being trusted/checked.
#   2. line-based corruption (proposal 3): every other text field (and the fingerprint
#      field when no fingerprint was sent) goes through
#      workflow_decision_service._text_is_corrupted() — kept in that module only, per
#      test_conversation_dry_run_0360.py:196-204's single-definition constraint.
#
# force_encoding_reason only bypasses layer 2 (the corruption heuristic). A layer-1
# fingerprint mismatch is rejected regardless of force -- the fingerprint comparison
# always runs first, so force is only ever consulted for text whose fingerprint (if
# any was supplied) already matched.
# task 1-3 / the review: the two notices that used to always go out in
# Korean regardless of locale branch, and the Korean field names (see
# _ENCODING_FIELD_LABELS["ko"] below: body/title-line) inserted verbatim into the
# response, are split into locale-neutral internal keys.
# Reuses the remote_tool_service._ERROR_MESSAGES pattern.
_ENCODING_GUARD_COPY = {
    "ko": {
        "fingerprint_mismatch": (
            "본문 지문이 어긋납니다: {mismatches}. 본문을 UTF-8 파일로 먼저 쓰고 그 "
            "파일에서 글자 수와 해시를 구해 다시 보내세요."
        ),
        "sha256_mismatch": "sha256 기대={expected} 실제={actual}",
        "chars_mismatch": "글자수 기대={expected} 실제={actual}",
        "chars_invalid": "body_chars 형식 오류: {value}",
        "corrupted": (
            "{field} 항목이 깨진 글자(예: ??????)로 보입니다. 본문을 UTF-8 파일로 먼저 "
            "쓰고, 그 파일에서 글자 수와 해시(body_chars/body_sha256)를 구한 다음 다시 "
            "보내세요. 정말 이대로 보내야 하면 force_encoding_reason에 사유(공백 제외 "
            "10자 이상)를 적어 다시 보내세요."
        ),
        # review has no force bypass -- this variant drops the
        # force_encoding_reason escape hatch entirely instead of describing one that
        # no longer works.
        "corrupted_no_force": (
            "{field} 항목이 깨진 글자(예: ??????)로 보입니다. 본문을 UTF-8 파일로 다시 "
            "작성해 그 파일에서 글자 수와 해시(body_chars/body_sha256)를 구한 다음 "
            "doc_path로 다시 제출하세요. 문자깨짐 상태로는 등록할 수 없습니다."
        ),
    },
    "en": {
        "fingerprint_mismatch": (
            "The body fingerprint does not match: {mismatches}. Write the body to a "
            "UTF-8 file first and compute the character count and hash from that file, "
            "then resend."
        ),
        "sha256_mismatch": "sha256 expected={expected} actual={actual}",
        "chars_mismatch": "char count expected={expected} actual={actual}",
        "chars_invalid": "invalid body_chars format: {value}",
        "corrupted": (
            "The {field} field looks like corrupted characters (e.g. ??????). Write "
            "the body to a UTF-8 file first, compute the character count and hash "
            "(body_chars/body_sha256) from that file, then resend. If you must send it "
            "as-is, add a reason (at least 10 non-whitespace characters) in "
            "force_encoding_reason and resend."
        ),
        "corrupted_no_force": (
            "The {field} field looks like corrupted characters (e.g. ??????). Rewrite "
            "the body as a UTF-8 file, compute the character count and hash "
            "(body_chars/body_sha256) from that file, then resubmit it as a doc_path. "
            "Corrupted content cannot be registered as-is."
        ),
    },
    "ja": {
        "fingerprint_mismatch": (
            "本文の指紋が一致しません: {mismatches}。本文を先にUTF-8ファイルとして書き出"
            "し、そのファイルから文字数とハッシュを求めて再送してください。"
        ),
        "sha256_mismatch": "sha256 期待値={expected} 実際値={actual}",
        "chars_mismatch": "文字数 期待値={expected} 実際値={actual}",
        "chars_invalid": "body_chars の形式が不正です: {value}",
        "corrupted": (
            "{field} 項目が文字化け(例: ??????)しているように見えます。本文を先にUTF-8"
            "ファイルとして書き出し、そのファイルから文字数とハッシュ(body_chars/"
            "body_sha256)を求めて再送してください。どうしてもこのまま送る必要がある場合"
            "は、force_encoding_reasonに理由(空白を除いて10文字以上)を記入して再送して"
            "ください。"
        ),
        "corrupted_no_force": (
            "{field} 項目が文字化け(例: ??????)しているように見えます。本文を先にUTF-8"
            "ファイルとして書き直し、そのファイルから文字数とハッシュ(body_chars/"
            "body_sha256)を求めてdoc_pathとして再提出してください。文字化けした状態の"
            "ままでは登録できません。"
        ),
    },
}

_ENCODING_FIELD_LABELS = {
    "ko": {"body": "본문", "title_line": "title: 줄"},
    "en": {"body": "body", "title_line": "title: line"},
    "ja": {"body": "本文", "title_line": "title: 行"},
}


def _encoding_guard(
    *,
    fields: dict[str, Optional[str]],
    fingerprint_field: Optional[str],
    body_sha256: Optional[str],
    body_chars,
    force_encoding_reason: Optional[str],
    locale: str = "ko",
    fingerprint_bypasses_corruption: bool = True,
    allow_force_bypass: bool = True,
    probe_status: Optional[str] = None,
    probe_received: Optional[str] = None,
    fingerprint_texts: Optional[list[str]] = None,
    trusted_transport: bool = False,
    hard_signals: bool = True,
) -> Optional[JSONResponse]:
    """Encoding verdict for one submission (None = accept).

    flowgate.v02gui.0009 (language-neutral, see ``encoding_probe``):
    - ``trusted_transport``: a browser session or FlowGate itself posts UTF-8 end to
      end, whatever the language, so nothing is checked at all.
    - ``probe_status`` (from ``encoding_probe.split_document_probe``): a broken probe is
      proof the worker's path lost Unicode and rejects even with a force reason; a
      matched probe proves the body file travelled intact, so the fingerprint field and
      the ``title:`` line taken from it skip every corruption check ('?' is punctuation).
      ``fields[fingerprint_field]`` is then the body WITHOUT the probe line.
    - ``fingerprint_texts``: the texts a fingerprint may have been computed from (the
      file as sent, probe line included, first). Defaults to the field value.
    - ``hard_signals``: also reject U+FFFD / reversible mojibake on fields that are not
      path-proven. Review keeps the legacy rule only (it has no force escape hatch).
    """
    from flowgate.ai.source import encoding_probe
    from flowgate.flow.workflow.decision import service as _wf_decision

    if trusted_transport:
        return None

    normalized_locale = template_provision.normalize_locale(locale)
    copy = _ENCODING_GUARD_COPY[normalized_locale]
    labels = _ENCODING_FIELD_LABELS[normalized_locale]

    if probe_status == encoding_probe.PROBE_BROKEN:
        return _fail(422, _probe_copy(
            "probe_broken", normalized_locale,
            received=encoding_probe.describe_received(probe_received),
        ))
    path_proven = probe_status == encoding_probe.PROBE_MATCHED
    proven_fields = {fingerprint_field, "title_line"} if path_proven else set()

    check_fields = dict(fields)
    fingerprint_matched_field: Optional[str] = None
    if fingerprint_field and (body_sha256 or body_chars is not None):
        candidates = list(fingerprint_texts or []) or [check_fields.get(fingerprint_field) or ""]
        mismatches: list[str] = []
        for index, text in enumerate(candidates):
            found = _fingerprint_mismatches(copy, text or "", body_sha256, body_chars)
            if not found:
                mismatches = []
                break
            if index == 0:
                mismatches = found
        if mismatches:
            return _fail(422, copy["fingerprint_mismatch"].format(mismatches="; ".join(mismatches)))
        if fingerprint_bypasses_corruption:
            fingerprint_matched_field = fingerprint_field

    # Fingerprint mismatches are rejected above unconditionally -- force only ever
    # reaches a corruption signal on text whose fingerprint (if any) already matched.
    # allow_force_bypass=False (review) skips this escape hatch
    # entirely -- corruption always falls through to the loop below regardless of
    # force_encoding_reason's length or content.
    reason = (force_encoding_reason or "").strip()
    if allow_force_bypass and len(reason.replace(" ", "")) >= 10:
        return None

    corrupted_key = "corrupted" if allow_force_bypass else "corrupted_no_force"
    for name, value in check_fields.items():
        if name in proven_fields:
            continue
        if hard_signals:
            signal = encoding_probe.hard_corruption_signal(value)
            if signal is not None:
                return _fail(422, _probe_copy(signal, normalized_locale))
        # A matched fingerprint is trusted over the question-mark heuristic (it proves
        # the hop after the file was written; the hard signals above still ran).
        if name == fingerprint_matched_field:
            continue
        if _wf_decision._text_is_corrupted(value):
            display_name = labels.get(name, name)
            return _fail(422, copy[corrupted_key].format(field=display_name))
    return None


def _fingerprint_mismatches(copy: dict, text: str, body_sha256, body_chars) -> list[str]:
    actual_sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    actual_chars = len(text)
    mismatches: list[str] = []
    if body_sha256 and str(body_sha256).strip().lower() != actual_sha256:
        mismatches.append(copy["sha256_mismatch"].format(expected=body_sha256, actual=actual_sha256))
    if body_chars is not None:
        try:
            if int(body_chars) != actual_chars:
                mismatches.append(copy["chars_mismatch"].format(expected=body_chars, actual=actual_chars))
        except (TypeError, ValueError):
            mismatches.append(copy["chars_invalid"].format(value=repr(body_chars)))
    return mismatches


def _probe_copy(key: str, locale: str, **kwargs) -> str:
    """The language-neutral verdict texts (probe_broken / replacement_char / mojibake).

    One copy for chat turns and documents: they give the same cause and the same fix.
    """
    from flowgate.workspace.conversation.turns import turn as conversation_turn_service

    return conversation_turn_service._encoding_violation_string(key, locale, **kwargs)


def _document_probe(token_rec: Optional[dict], text: Optional[str]) -> tuple[Optional[str], str, Optional[str]]:
    """Split this token's encoding probe off a submitted document body.

    Returns ``(body_without_probe, status, received)``; ``text`` None stays None.
    """
    from flowgate.ai.source import encoding_probe

    if text is None:
        return None, encoding_probe.PROBE_ABSENT, None
    expected = encoding_probe.probe_for(str((token_rec or {}).get("token_id") or ""))
    return encoding_probe.split_document_probe(text, expected)


def _encoding_validation_result(
    *,
    fields: dict[str, Optional[str]],
    fingerprint_field: Optional[str],
    body_sha256: Optional[str],
    body_chars,
    force_encoding_reason: Optional[str],
    fingerprint_bypasses_corruption: bool = True,
) -> dict:
    """Structured provenance for a dry-run that _encoding_guard already passed.

    0545 T0014: worker/receipt/response all need the SAME corruption/fingerprint/force
    facts _encoding_guard already decided, not a second recomputation of them. This
    mirrors the guard's field selection and fingerprint math exactly, but (unlike the
    guard) never short-circuits on a valid force reason -- it always evaluates the
    fingerprint and corruption facts so force_used can report whether force was
    actually needed to bypass a real corruption signal, per T0014 §7.
    """
    from flowgate.flow.workflow.decision import service as _wf_decision

    check_fields = dict(fields)
    fingerprint_supplied = bool(fingerprint_field and (body_sha256 or body_chars is not None))
    fingerprint_matched = False
    if fingerprint_supplied:
        if fingerprint_bypasses_corruption:
            text = check_fields.pop(fingerprint_field, None) or ""
        else:
            text = check_fields.get(fingerprint_field) or ""
        actual_sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
        actual_chars = len(text)
        matched = True
        if body_sha256 and str(body_sha256).strip().lower() != actual_sha256:
            matched = False
        if body_chars is not None:
            try:
                if int(body_chars) != actual_chars:
                    matched = False
            except (TypeError, ValueError):
                matched = False
        fingerprint_matched = matched

    corruption_detected = any(
        _wf_decision._text_is_corrupted(value) for value in check_fields.values()
    )

    reason = (force_encoding_reason or "").strip()
    force_reason_valid = len(reason.replace(" ", "")) >= 10
    force_used = corruption_detected and force_reason_valid

    return {
        "validated_at": now_iso(),
        "corruption_detected": corruption_detected,
        "fingerprint_supplied": fingerprint_supplied,
        "fingerprint_matched": fingerprint_matched,
        "force_used": force_used,
        "body_sha256_present": body_sha256 is not None,
        "body_chars_present": body_chars is not None,
    }
