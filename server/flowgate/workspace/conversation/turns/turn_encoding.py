"""Corrupted-body guard and body-fingerprint match of conversation turns, with its log records.

The one upward import this guard needs (``encoding_probe``) is made here only; ``turn`` takes it
from this module. ``turn`` re-exports every name defined here.
"""
from __future__ import annotations

import hashlib
import logging
from typing import Any, Optional

from flowgate.account.identity.repository.users import SYSTEM_USER_ID
from flowgate.workspace.document.core import service as document_service
from flowgate.ai.source import encoding_probe

_log = logging.getLogger(__name__)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# ── Corrupted-body guard + body-fingerprint match ──
# Shared by append_turn (raises) and dry_run_append (reports) so both give the exact
# same verdict for the same input. Fingerprints are checked against body_raw, i.e.
# BEFORE normalize_body() — normalize_body's NFC/newline/trailing-space changes are not
# something the sender can reliably reproduce client-side, so pinning the contract to
# the original text is the only version of it that holds.
_ENCODING_VIOLATION_STRINGS = {
    "ko": {
        "sha256_mismatch": "sha256 기대={expected} 실제={actual}",
        "chars_mismatch": "글자수 기대={expected} 실제={actual}",
        "chars_format_error": "body_chars 형식 오류: {value!r}",
        "fingerprint_violation": (
            "본문 지문이 어긋납니다: {mismatches}. 본문을 UTF-8 파일로 "
            "먼저 쓰고 그 파일에서 글자 수와 해시를 구해 다시 보내거나, "
            "force_encoding_reason에 사유(공백 제외 10자 이상)를 적어 다시 보내세요."
        ),
        "corrupted_body": (
            "본문이 깨진 글자(예: ??????)로 보입니다. 본문을 UTF-8 파일로 먼저 쓰고, 그 "
            "파일에서 글자 수와 해시(body_chars/body_sha256)를 구한 다음 다시 보내세요. "
            "정말 이대로 보내야 하면 force_encoding_reason에 사유(공백 제외 10자 이상)를 "
            "적어 다시 보내세요."
        ),
        # language-neutral verdicts (encoding_probe).
        "probe_broken": (
            "본문 마지막 줄의 인코딩 탐침이 이 요청의 값과 다릅니다(받은 값: {received}). "
            "전송 경로(셸 파이프·리다이렉트·명령줄 인자 등)에서 유니코드 문자가 손실됐다는 "
            "뜻이라 본문도 함께 깨졌을 가능성이 높습니다. 본문을 UTF-8 파일로 쓰고, 그 파일을 "
            "읽어 ensure_ascii JSON(예: Python json.dumps 기본값)으로 보내는 스크립트로 "
            "다시 보내세요. 탐침은 프롬프트에 적힌 값을 그대로 본문 파일 마지막 줄에 넣으세요."
        ),
        "replacement_char": (
            "본문에 대체 문자(U+FFFD)가 있습니다. 전송 중 디코딩이 실패했다는 신호입니다. "
            "본문을 UTF-8 파일로 쓰고 ensure_ascii JSON으로 다시 보내세요. 이 글자가 정말 "
            "본문의 일부라면 프롬프트의 인코딩 탐침을 본문 마지막 줄에 넣어 경로를 증명하세요."
        ),
        "mojibake": (
            "본문에 잘못 디코딩된 글자(모지바케)로 보이는 줄이 있습니다. 전송 경로가 UTF-8 "
            "바이트를 다른 코드페이지로 읽었다는 신호입니다. 본문을 UTF-8 파일로 쓰고 "
            "ensure_ascii JSON으로 다시 보내세요. 정상 본문이라면 프롬프트의 인코딩 탐침을 "
            "본문 마지막 줄에 넣어 경로를 증명하세요."
        ),
    },
    "en": {
        "sha256_mismatch": "expected sha256={expected} actual={actual}",
        "chars_mismatch": "expected char count={expected} actual={actual}",
        "chars_format_error": "body_chars has an invalid format: {value!r}",
        "fingerprint_violation": (
            "The body fingerprint does not match: {mismatches}. Write the body to a "
            "UTF-8 file first and compute the char count/hash from that file, or "
            "resend with force_encoding_reason (10+ non-whitespace characters)."
        ),
        "corrupted_body": (
            "The body looks like corrupted text (e.g. ??????). Write it to a UTF-8 "
            "file first, compute the char count/hash (body_chars/body_sha256) from "
            "that file, then resend. If you really must send it as-is, resend with "
            "force_encoding_reason (10+ non-whitespace characters)."
        ),
        "probe_broken": (
            "The encoding probe on the last line of the body does not match this request's "
            "value (received: {received}). The transport path (shell pipe, redirect, "
            "command-line argument ...) lost Unicode characters, so the body is most likely "
            "damaged too. Write the body to a UTF-8 file and resend it with a script that "
            "reads the file and posts ensure_ascii JSON (e.g. Python json.dumps defaults). "
            "Put the probe exactly as written in the prompt on the last line of the body file."
        ),
        "replacement_char": (
            "The body contains the replacement character U+FFFD, a sign that decoding failed "
            "in transit. Write the body to a UTF-8 file and resend it as ensure_ascii JSON. "
            "If the character really belongs to the body, prove the path by putting the "
            "prompt's encoding probe on the last line of the body."
        ),
        "mojibake": (
            "The body has a line that reads as mis-decoded text (mojibake): the transport "
            "path read UTF-8 bytes through another codepage. Write the body to a UTF-8 file "
            "and resend it as ensure_ascii JSON. If the body is correct, prove the path by "
            "putting the prompt's encoding probe on the last line of the body."
        ),
    },
    "ja": {
        "sha256_mismatch": "sha256 期待値={expected} 実際値={actual}",
        "chars_mismatch": "文字数 期待値={expected} 実際値={actual}",
        "chars_format_error": "body_chars の形式が不正です: {value!r}",
        "fingerprint_violation": (
            "本文の指紋が一致しません: {mismatches}。本文をUTF-8ファイルとして先に書き出し、"
            "そのファイルから文字数とハッシュを求めて送り直すか、force_encoding_reason に"
            "理由（空白を除き10文字以上）を書いて送り直してください。"
        ),
        "corrupted_body": (
            "本文が文字化け（例: ??????）しているようです。本文をUTF-8ファイルとして先に書き出し、"
            "そのファイルから文字数とハッシュ（body_chars/body_sha256）を求めてから送り直してください。"
            "どうしてもこのまま送る必要がある場合は、force_encoding_reason に理由"
            "（空白を除き10文字以上）を書いて送り直してください。"
        ),
        "probe_broken": (
            "本文最終行のエンコーディング検査行がこのリクエストの値と一致しません（受信値: {received}）。"
            "送信経路（シェルのパイプ・リダイレクト・コマンドライン引数など）でUnicode文字が失われた"
            "ということなので、本文も壊れている可能性が高いです。本文をUTF-8ファイルとして書き出し、"
            "そのファイルを読んで ensure_ascii JSON（例: Python json.dumps の既定値）で送るスクリプトで"
            "送り直してください。検査行はプロンプトに書かれた値をそのまま本文ファイルの最終行に入れてください。"
        ),
        "replacement_char": (
            "本文に置換文字（U+FFFD）があります。送信中にデコードが失敗した兆候です。本文をUTF-8"
            "ファイルとして書き出し、ensure_ascii JSON で送り直してください。この文字が本当に本文の"
            "一部であれば、プロンプトのエンコーディング検査行を本文の最終行に入れて経路を証明してください。"
        ),
        "mojibake": (
            "本文に誤デコードされた文字（文字化け）に見える行があります。送信経路がUTF-8のバイトを"
            "別のコードページで読んだ兆候です。本文をUTF-8ファイルとして書き出し、ensure_ascii JSON で"
            "送り直してください。正しい本文であれば、プロンプトのエンコーディング検査行を本文の最終行に"
            "入れて経路を証明してください。"
        ),
    },
}


def _encoding_violation_string(key: str, locale: str, **kwargs) -> str:
    strings = _ENCODING_VIOLATION_STRINGS.get(locale) or _ENCODING_VIOLATION_STRINGS["ko"]
    return strings[key].format(**kwargs)


def _expected_probe(actor: Optional[dict[str, Any]]) -> Optional[str]:
    """The encoding probe a worker actor's token must end its body with (None otherwise)."""
    if not actor or actor.get("kind") != "worker":
        return None
    return encoding_probe.probe_for(str((actor.get("token") or {}).get("token_id") or ""))


def _encoding_violation(
    *,
    body_raw: str,
    body_sha256: Optional[str],
    body_chars: Optional[int],
    force_encoding_reason: Optional[str],
    locale: str = "ko",
    probe_status: str = encoding_probe.PROBE_ABSENT,
    probe_received: Optional[str] = None,
    checked_body: Optional[str] = None,
    trusted_transport: bool = False,
) -> Optional[str]:
    """Encoding verdict for one turn body (None = accept).

    ``probe_status`` comes from ``encoding_probe.split_probe``.
    A broken probe is proof the path lost Unicode, so it rejects even with a force
    reason. A matched probe proves the body file travelled intact, so no corruption
    heuristic runs at all -- '?' is just punctuation then. ``trusted_transport``
    (a browser session or FlowGate itself, both UTF-8 end to end) skips the
    heuristics the same way. ``checked_body`` is the body with the probe line
    removed; the fingerprint is still checked against ``body_raw`` (the file the
    sender hashed, probe line included).
    """
    if probe_status == encoding_probe.PROBE_BROKEN:
        return _encoding_violation_string(
            "probe_broken", locale, received=encoding_probe.describe_received(probe_received)
        )
    path_proven = trusted_transport or probe_status == encoding_probe.PROBE_MATCHED
    text = body_raw if checked_body is None else checked_body

    reason = (force_encoding_reason or "").strip()
    if len(reason.replace(" ", "")) >= 10:
        return None

    if body_sha256 or body_chars is not None:
        actual_sha256 = _sha256(body_raw)
        actual_chars = len(body_raw)
        mismatches = []
        if body_sha256 and str(body_sha256).strip().lower() != actual_sha256:
            mismatches.append(_encoding_violation_string(
                "sha256_mismatch", locale, expected=body_sha256, actual=actual_sha256
            ))
        if body_chars is not None:
            try:
                if int(body_chars) != actual_chars:
                    mismatches.append(_encoding_violation_string(
                        "chars_mismatch", locale, expected=body_chars, actual=actual_chars
                    ))
            except (TypeError, ValueError):
                mismatches.append(_encoding_violation_string(
                    "chars_format_error", locale, value=body_chars
                ))
        if mismatches:
            return _encoding_violation_string(
                "fingerprint_violation", locale, mismatches="; ".join(mismatches)
            )
        # Fingerprint matched: trust it over the question-mark heuristic. It only proves
        # the hop after the file was written, so the language-neutral signals still run.
        return None if path_proven else _hard_signal_violation(text, locale)

    if path_proven:
        return None
    hard = _hard_signal_violation(text, locale)
    if hard is not None:
        return hard

    from flowgate.flow.workflow.decision import service as workflow_decision_service

    # Legacy signal for a worker that sent neither probe nor fingerprint.
    if workflow_decision_service._text_is_corrupted(text):
        return _encoding_violation_string("corrupted_body", locale)
    return None


def _hard_signal_violation(text: str, locale: str) -> Optional[str]:
    signal = encoding_probe.hard_corruption_signal(text)
    if signal is None:
        return None
    return _encoding_violation_string(signal, locale)


def _log_encoding_verdict(
    doc_id: str, actor: dict[str, Any], probe_status: str, violation: Optional[str],
    dry_run: bool = False,
) -> None:
    """Metering for the probe rollout: one line per worker verdict, never the body."""
    if actor.get("kind") != "worker":
        return
    try:
        token = actor.get("token") or {}
        _log.info(
            "chat_encoding_verdict doc=%s provider=%s probe=%s rejected=%s dry_run=%s",
            doc_id, token.get("provider_id") or "-", probe_status, violation is not None, dry_run,
        )
    except Exception:
        pass


def _log_force_encoding_reason(doc_id: str, actor: dict[str, Any], reason: str) -> None:
    """Best-effort audit trail: conversation_turns has no meta column, so
    the bypass reason goes to db_events instead — never blocks the append it guards."""
    try:
        import json as _json

        from flowgate.flow.workflow.repository import workflow_events as _db_events

        doc = document_service.get_document(doc_id)
        actor_id = (
            actor.get("user_id")
            or (actor.get("token") or {}).get("issued_to")
            or SYSTEM_USER_ID
        )
        _db_events.create({
            "event_type": "action_taken",
            "project_id": (doc or {}).get("project_id"),
            "group_id": (doc or {}).get("group_id"),
            "document_id": None,
            "actor_user_id": str(actor_id),
            "from_state": None,
            "to_state": None,
            "metadata": _json.dumps(
                {"action_code": "force_encoding_reason_used", "doc_id": doc_id, "reason": reason},
                ensure_ascii=False,
            ),
        })
    except Exception:
        _log.warning("force_encoding_reason event log failed (ignored)", exc_info=True)
