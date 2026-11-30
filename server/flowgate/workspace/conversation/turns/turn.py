"""Shared human/AI append service for conversation turns."""
from __future__ import annotations

import hashlib
import logging
import os
import re
import sqlite3
import time
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from flowgate.workspace.conversation.turns import wire_format as legacy_conversation
from flowgate.workspace.document.workflow import process as process_service
from flowgate.ai.providers.repository import ai_providers
from flowgate.workspace.conversation.repository import conversation_turns as turn_store
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.workspace.document.core import service as document_service
from flowgate.ai.source import encoding_probe
from flowgate.workspace.conversation.media import image as message_image_service
from flowgate.workspace.conversation.media import audio as message_audio_service
from flowgate.workspace.conversation.turns import attachment_links as conversation_attachment_links
from flowgate.workspace.voice.errors import VoiceError
from flowgate.infra.storage import paths as storage_paths

TURN_BODY_BYTE_MAX = 65_536
IDEMPOTENCY_KEY_LEN_MIN = 8
IDEMPOTENCY_KEY_LEN_MAX = 200
BODY_HASH_ALGO = "sha256"
SEQ_RETRY_MAX = 5
SEQ_RETRY_BACKOFF_MS = (10, 20, 30, 40, 50)
MIGRATION_BATCH_TURNS = 200
MIGRATION_MAX_TURNS_PER_DOC = 5_000
CONVERSATION_TYPE_CODES = {"CH"}

# ── Transition guard: reject obsolete full-body submissions (0344.0005-L §2-16) ────────────────────
# 0344.0008-TR attempted this final step, but it remained unfinished after rejection (0432.0003-NR §4·§7-1).
# Both entry points, worker inbox edit and session PATCH /documents/{doc_id}/content, must return
# the same sentence, so keep the text in this single location. Envelope shapes differ by API family
# (0344.0004-P §0-5: sessions use HTTPException(detail), workers use _fail's error_message).
FULL_BODY_EDIT_MESSAGE_TEMPLATE = (
    "This conversation no longer accepts a full-body edit. "
    "Append one turn: POST /api/v1/conversation/{doc_id}/turn"
)

_log = logging.getLogger(__name__)


def full_body_edit_message(doc_id: str) -> str:
    """L §2-16 guidance text. Fill ``{doc_id}`` with the actual document ID so the worker
    can copy the URL directly from the response and call it."""
    return FULL_BODY_EDIT_MESSAGE_TEMPLATE.format(doc_id=doc_id)


def is_full_body_edit_blocked(doc_type_code: Optional[str], doc_id: str) -> bool:
    """Whether this is a migrated conversation (CH) whose full-body replacement must be rejected.

    Exactly as L §2-16 specifies: true only for conversation type with ``migration_state == "migrated"``.
    Do not apply to unmigrated conversations (``pending`` / ``in_progress`` / ``failed``):
    their file remains authoritative.

    The check is **read-only**. Calling a lazy migration function such as
    ``conversation_query_service._ensure_readable_rows()`` would introduce side effects and mutate the DB during dry-run.
    Fail open on lookup failure (as ``_disposed_group_fail`` does): the risk in this change is
    interrupting active conversations, rather than blocking too little.
    """
    if (doc_type_code or "").upper() not in CONVERSATION_TYPE_CODES:
        return False
    if not doc_id:
        return False
    try:
        return turn_store.migration_state(doc_id) == "migrated"
    except Exception:  # noqa: BLE001 — fail open, same as the disposed-group guard
        _log.warning("migration_state lookup failed for %s; full-body edit allowed", doc_id)
        return False


@dataclass
class ConversationTurnError(Exception):
    status_code: int
    message: str
    code: Optional[str] = None
    unknown_keys: Optional[list[str]] = None

    def detail(self):
        if self.code:
            return {"code": self.code, "message": self.message, "unknown_keys": self.unknown_keys or []}
        return self.message

    def __str__(self) -> str:
        return self.message


def _validate_attachment_links(doc: dict, body: str) -> None:
    unknown = conversation_attachment_links.unknown_keys(doc, body)
    if unknown:
        raise ConversationTurnError(422, "Attachment links must refer to files in this Flow.",
                                    "attachment_link_unknown", unknown)


def normalize_body(raw: str) -> str:
    value = unicodedata.normalize("NFC", raw or "")
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = "\n".join(line.rstrip() for line in value.split("\n"))
    return value.strip()


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _validate_input(body_raw: str, idempotency_key: str) -> tuple[str, str, str, str]:
    body = normalize_body(body_raw)
    if not body:
        raise ConversationTurnError(422, "Turn body must not be empty.")
    if len(body.encode("utf-8")) > TURN_BODY_BYTE_MAX:
        raise ConversationTurnError(422, "Turn body exceeds the size limit.")
    key = (idempotency_key or "").strip()
    if not IDEMPOTENCY_KEY_LEN_MIN <= len(key) <= IDEMPOTENCY_KEY_LEN_MAX:
        raise ConversationTurnError(422, "idempotency_key is required (8..200 chars).")
    return body, key, _sha256(body), _sha256(key)


# ── Corrupted-body guard + body-fingerprint match (proposals 3+4, the earlier implementation) ──
# Shared by append_turn (raises) and dry_run_append (reports) so both give the exact
# same verdict for the same input — the the earlier implementation common rule ("a dry run and a real
# registration must always reach the same verdict"). Fingerprints are checked against body_raw, i.e.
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
            or "unknown"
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


def _provider_row(project_id: Optional[str], provider_id: str) -> Optional[dict]:
    row = ai_providers.get_row(project_id, provider_id) if project_id else None
    row = row or ai_providers.get_row(None, provider_id)
    # A personal AI (owner_scope='user') is in neither scope above; without this the
    # turn and the participant row were stored under the bare provider id
    #. Name-only lookup, no secret columns.
    return row or ai_providers.get_public_row(provider_id)


def resolve_actor(actor: dict[str, Any], display_name_hint: Optional[str] = None) -> dict:
    kind = actor.get("kind")
    if kind == "session":
        user_id = str(actor.get("user_id") or "")
        if not user_id:
            raise ConversationTurnError(401, "Invalid session actor.")
        return {
            "speaker": "user",
            "participant_key": turn_store.compose_participant_key("user", user_id),
            "display_name": actor.get("user_name") or actor.get("username") or user_id,
            "locale": actor.get("locale") if actor.get("locale") in {"ko", "en", "ja"} else "ko",
            "source_run_id": None,
        }
    if kind == "worker":
        token = actor.get("token") or {}
        token_id = str(token.get("token_id") or "")
        provider_id = token.get("provider_id")
        if provider_id:
            participant = turn_store.compose_participant_key("provider", str(provider_id))
            provider = _provider_row(token.get("project"), str(provider_id))
            name = (provider or {}).get("name") or str(provider_id)
        else:
            participant = turn_store.compose_participant_key("provider", f"unbound:{token_id}")
            name = (display_name_hint or "").strip() or token_id
        return {
            "speaker": "ai",
            "participant_key": participant,
            "display_name": name,
            "locale": None,
            "source_run_id": token.get("ai_run_id"),
        }
    if kind == "system":
        # FlowGate itself speaks in a chat (the chat commit point's
        # outcome). Its own speaker, so a screen never takes it for the AI's reply.
        return {
            "speaker": "system",
            "participant_key": turn_store.compose_participant_key("system", "flowgate"),
            "display_name": actor.get("display_name") or "FlowGate",
            "locale": None,
            "source_run_id": actor.get("run_id"),
        }
    raise ConversationTurnError(401, "Invalid conversation actor.")


def _turn_wire(row: dict, *, images=None) -> dict:
    from flowgate.ai.invoke.repository import chat_ai_leases
    return {
        "seq": int(row["seq"]),
        "speaker": row["speaker"],
        "participant_key": row["participant_key"],
        "display_name": row.get("display_name"),
        "locale": row.get("locale"),
        "body": "" if row.get("deleted_at") else row["body"],
        "attachment_links": conversation_attachment_links.statuses(row.get("doc_id"), "" if row.get("deleted_at") else row["body"]),
        "audio": message_audio_service.for_turn(row),
        "message_version": int(row.get("message_version") or 1),
        "edited_at": row.get("edited_at"),
        "deleted_at": row.get("deleted_at"),
        "images": [] if row.get("deleted_at") else (message_image_service.for_turn(row.get("doc_id"), int(row["seq"]))
                   if images is None else images),
        "based_on_seq": int(row.get("based_on_seq") or 0),
        "stale_since_seq": (
            int(row["stale_since_seq"]) if row.get("stale_since_seq") is not None else None
        ),
        "source_run_id": row.get("source_run_id"),
        "observed_during_card_run": (
            row.get("speaker") == "ai" and
            chat_ai_leases.observation(row.get("source_run_id"), row.get("doc_id"))
        ),
        "created_at": row["created_at"],
    }


def turn_wire(row: dict, *, images=None) -> dict:
    """Public alias — the turn object of the plan, built in exactly one place.

    Both HTTP families and the SSE payload must serialize a turn identically (the plan
    §0-1); the query adapter and the event publisher call this rather than each
    growing their own copy.
    """
    return _turn_wire(row, images=images)


def participant_wire(row: dict) -> dict:
    """The participant object of the plan, built from a stored row alone.

    `last_viewed_seq` stays out of the wire on purpose: the earlier implementation splits the cursor
    into two columns but keeps the schema the plan defined.
    """
    return {
        "participant_key": row["participant_key"],
        "kind": row.get("kind"),
        "display_name": row.get("display_name"),
        "first_seen_seq": int(row.get("first_seen_seq") or 0),
        "last_read_seq": int(row.get("last_read_seq") or 0),
        "last_written_seq": int(row.get("last_written_seq") or 0),
        "last_seen_at": row.get("last_seen_at"),
    }


def _participant_wire(row: Optional[dict], resolved: dict) -> dict:
    row = row or {}
    return {
        "participant_key": resolved["participant_key"],
        "kind": resolved["speaker"],
        "display_name": row.get("display_name") or resolved.get("display_name"),
        "first_seen_seq": int(row.get("first_seen_seq") or 0),
        "last_read_seq": int(row.get("last_read_seq") or 0),
        "last_written_seq": int(row.get("last_written_seq") or 0),
        "last_seen_at": row.get("last_seen_at"),
    }


def _result(doc_id: str, row: dict, resolved: dict, replayed: bool) -> dict:
    participant = turn_store.get_participant(doc_id, resolved["participant_key"])
    return {
        "ok": True,
        "doc_id": doc_id,
        "replayed": replayed,
        "head_seq": turn_store.current_head_seq(doc_id),
        "turn": _turn_wire(row),
        "me": _participant_wire(participant, resolved),
    }


def _replay_or_conflict(
    doc_id: str, existing: dict, body_hash: str, resolved: dict, images=None, audio_id=None
) -> dict:
    if existing.get("audio_id") != audio_id:
        raise ConversationTurnError(409, "idempotency_key already used with different audio.")
    expected_images = [] if images is None else images
    actual_images = [i["image_id"] for i in message_image_service.for_turn(doc_id, existing["seq"])]
    if actual_images != expected_images:
        raise ConversationTurnError(409, "idempotency_key already used with different images.")
    if existing.get("body_hash") != body_hash:
        raise ConversationTurnError(409, "idempotency_key already used with a different body.")
    if existing.get("participant_key") != resolved["participant_key"]:
        raise ConversationTurnError(409, "idempotency_key already used by another participant.")
    return _result(doc_id, existing, resolved, True)


def _is_unique_violation(exc: BaseException) -> bool:
    if isinstance(exc, sqlite3.IntegrityError):
        return "unique" in str(exc).lower()
    code = getattr(exc, "pgcode", None) or getattr(exc, "sqlstate", None)
    if code == "23505":
        return True
    args = getattr(exc, "args", ())
    return bool(args and (args[0] == 1062 or "duplicate" in str(exc).lower()))


def _document_path(doc: dict) -> Optional[Path]:
    raw = (doc.get("file_path") or "").strip()
    if not raw:
        return None
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate
    resolved = storage_paths.resolve_storage_path(
        raw, doc.get("project_id"), branch=(doc.get("branch") or "main")
    )
    return resolved


def _legacy_slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFC", value).lower()).strip("-")
    return slug or "unknown"


def _legacy_participant(doc: dict, turn: dict) -> str:
    if turn.get("speaker") == "user":
        return turn_store.compose_participant_key("user", str(doc.get("owner_id") or "legacy"))
    provider_name = (turn.get("provider") or "").strip()
    if provider_name:
        for scope in (doc.get("project_id"), None):
            for provider in ai_providers.list_scope(scope):
                if (provider.get("name") or "").strip().casefold() == provider_name.casefold():
                    return turn_store.compose_participant_key("provider", provider["provider_id"])
        return turn_store.compose_participant_key("provider", f"legacy:{_legacy_slug(provider_name)}")
    return turn_store.compose_participant_key("provider", "legacy:unknown")


def _valid_timestamp(value: Any, fallback: str) -> str:
    if isinstance(value, str):
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
            return value
        except ValueError:
            pass
    return fallback


def migrate_conversation(doc_id: str) -> bool:
    """Idempotently migrate one legacy CH markdown body into turn rows."""
    if turn_store.migration_state(doc_id) == "migrated":
        return True
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise ConversationTurnError(404, f"Document not found: {doc_id}")
    if (doc.get("type_code") or "").upper() not in CONVERSATION_TYPE_CODES:
        raise ConversationTurnError(400, "Not a conversation document.")
    owner = f"migration:{uuid.uuid4().hex}"
    if not turn_store.acquire_migration_lock(doc_id, owner):
        return False
    try:
        turn_store.reset_migration_data(doc_id, owner)
        path = _document_path(doc)
        content = path.read_text(encoding="utf-8") if path and path.is_file() else ""
        parsed = legacy_conversation.parse_conversation(content)
        turns = parsed["turns"]
        if len(turns) > MIGRATION_MAX_TURNS_PER_DOC:
            raise ValueError(f"conversation has more than {MIGRATION_MAX_TURNS_PER_DOC} turns")
        fallback_ts = doc.get("created_at") or now_iso()
        for start in range(0, len(turns), MIGRATION_BATCH_TURNS):
            with get_store().transaction():
                for offset, legacy in enumerate(turns[start:start + MIGRATION_BATCH_TURNS], start=start + 1):
                    speaker = legacy.get("speaker") if legacy.get("speaker") in {"user", "ai"} else "user"
                    body = normalize_body(legacy.get("body") or "")
                    key = f"migrate:{doc_id}:{offset}"
                    turn_store.insert_migrated_turn(
                        doc_id=doc_id,
                        seq=offset,
                        speaker=speaker,
                        participant_key=_legacy_participant(doc, legacy),
                        display_name=legacy.get("provider") if speaker == "ai" else None,
                        locale=legacy.get("locale") if speaker == "user" else None,
                        body=body,
                        body_hash=_sha256(body),
                        based_on_seq=offset - 1,
                        idempotency_key=key,
                        idempotency_hash=_sha256(key),
                        created_at=_valid_timestamp(legacy.get("ts"), fallback_ts),
                    )
        with get_store().transaction():
            turn_store.rebuild_participants(doc_id)
            turn_store.mark_migrated(doc_id, owner, parsed["intro"], len(turns))
        return turn_store.migration_state(doc_id) == "migrated"
    except Exception as exc:
        try:
            turn_store.mark_failed(doc_id, owner, str(exc))
        except Exception:
            _log.exception("conversation migration cleanup failed for %s", doc_id)
        return False


def _validate_document_for_append(doc_id: str) -> dict:
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise ConversationTurnError(404, f"Document not found: {doc_id}")
    if (doc.get("type_code") or "").upper() not in CONVERSATION_TYPE_CODES:
        raise ConversationTurnError(400, "Not a conversation document.")
    if process_service.is_group_disposed(doc.get("group_id")):
        raise ConversationTurnError(409, "Modification not allowed: the group has been disposed.")
    final_approved = document_service.is_final_approved(doc)
    if not document_service.is_document_editable(doc, final_approved=final_approved):
        raise ConversationTurnError(422, "Conversation is closed for new turns.")
    state = turn_store.migration_state(doc_id)
    if state == "failed":
        raise ConversationTurnError(409, "Conversation migration failed; the document is read-only.")
    if state != "migrated" and not migrate_conversation(doc_id):
        raise ConversationTurnError(409, "Conversation migration is not complete.")
    return doc


def replay_turn(
    *, doc_id: str, actor: dict[str, Any], body_raw: str,
    idempotency_key: str, display_name_hint: Optional[str] = None,
) -> Optional[dict]:
    """Replay a recorded request without requiring an unused worker token."""
    # The stored hash is of the body without the encoding probe (see append_turn).
    checked_body, _status, _received = encoding_probe.split_probe(body_raw, _expected_probe(actor))
    body, _key, body_hash, idempotency_hash = _validate_input(checked_body, idempotency_key)
    del body
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise ConversationTurnError(404, f"Document not found: {doc_id}")
    if (doc.get("type_code") or "").upper() not in CONVERSATION_TYPE_CODES:
        raise ConversationTurnError(400, "Not a conversation document.")
    resolved = resolve_actor(actor, display_name_hint)
    existing = turn_store.get_turn_by_idempotency_hash(doc_id, idempotency_hash)
    return None if existing is None else _replay_or_conflict(doc_id, existing, body_hash, resolved)


class TurnTiming:
    """Debug-only fixed-field timing. Never serializes a request, actor or body."""

    def __init__(self, trace_id: str, doc_id: str):
        self.trace_id = trace_id if re.fullmatch(r"ct-[a-zA-Z0-9-]{1,64}", trace_id or "") else None
        self.doc_id = doc_id if re.fullmatch(r"[a-zA-Z0-9_.-]{1,200}", doc_id or "") else None
        self.started = time.perf_counter()
        self.previous = self.started

    def mark(self, stage: str, status: Optional[int] = None) -> None:
        try:
            if not self.trace_id:
                return
            now = time.perf_counter()
            record = timing_record(self.trace_id, self.doc_id, stage, self.started, self.previous, now, status)
            self.previous = now
            _log.debug("conversation_timing %s", record)
        except Exception:
            pass  # Diagnostic failures never alter acceptance or replay.


def timing_record(trace_id, doc_id, stage, started, previous, now, status=None):
    """Pure allowlisted record; callers supply monotonic times in seconds."""
    trace_id = trace_id if isinstance(trace_id, str) and re.fullmatch(r"ct-[a-zA-Z0-9-]{1,64}", trace_id) else "ct-invalid"
    doc_id = doc_id if isinstance(doc_id, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,200}", doc_id) else None
    if stage not in {"received", "commit", "replay", "hooks_end", "broadcast_end", "response"}:
        stage = "response"
    return {"trace_id": trace_id, "doc_id": doc_id, "stage": stage,
            "ms": max(0.0, (now - started) * 1000),
            "delta_ms": max(0.0, (now - previous) * 1000),
            "status": status if isinstance(status, int) else None}


def append_turn(
    *,
    doc_id: str,
    actor: dict[str, Any],
    body_raw: str,
    idempotency_key: str,
    based_on_seq: Optional[int] = None,
    display_name_hint: Optional[str] = None,
    after_commit: Optional[Callable[[dict], None]] = None,
    body_sha256: Optional[str] = None,
    body_chars: Optional[int] = None,
    force_encoding_reason: Optional[str] = None,
    locale: str = "ko",
    timing: Optional[TurnTiming] = None,
    images: Optional[list[str]] = None,
    audio_id: Optional[str] = None,
    naming_title: Optional[str] = None,
    naming_flow_title: Optional[str] = None,
) -> dict:
    """Append one turn for either a session user or a token-bound AI worker."""
    if audio_id is not None:
        try:
            body_raw = message_audio_service.prepare(_validate_document_for_append(doc_id), actor, body_raw, audio_id)
        except VoiceError as exc:
            raise ConversationTurnError(exc.status_code, exc.code) from exc
    # a worker's body ends with its token's encoding probe; it is
    # verified and removed here, so the stored turn (and its idempotency hash) never
    # carries it.
    checked_body, probe_status, probe_received = encoding_probe.split_probe(
        body_raw, _expected_probe(actor)
    )
    body, key, body_hash, idempotency_hash = _validate_input(checked_body, idempotency_key)
    # reject a corrupted/fingerprint-mismatched body here — before any
    # side effect, including _validate_document_for_append's possible migration write.
    # only a worker's transport can be lossy. A browser session
    # posts UTF-8 JSON whatever the language, and a system turn is FlowGate's own text.
    _violation = _encoding_violation(
        body_raw=body_raw,
        body_sha256=body_sha256,
        body_chars=body_chars,
        force_encoding_reason=force_encoding_reason,
        locale=locale,
        probe_status=probe_status,
        probe_received=probe_received,
        checked_body=checked_body,
        trusted_transport=actor.get("kind") != "worker",
    )
    _log_encoding_verdict(doc_id, actor, probe_status, _violation)
    if _violation is not None:
        raise ConversationTurnError(422, _violation)
    if (force_encoding_reason or "").strip():
        _log_force_encoding_reason(doc_id, actor, force_encoding_reason)
    doc = _validate_document_for_append(doc_id)
    resolved = resolve_actor(actor, display_name_hint)

    try:
        images = message_image_service.validate_ids(images)
    except message_image_service.MessageImageError as exc:
        raise ConversationTurnError(exc.status, exc.code) from exc

    # Cheap replay path.  The unique constraints remain the authority for the race
    # where two requests both observe absence below.
    existing = turn_store.get_turn_by_idempotency_hash(doc_id, idempotency_hash)
    if existing is not None:
        if timing is not None:
            timing.mark("replay")
        return _replay_or_conflict(doc_id, existing, body_hash, resolved, images, audio_id)

    last_exc: Optional[BaseException] = None
    for attempt in range(SEQ_RETRY_MAX + 1):
        try:
            with get_store().transaction():
                _validate_attachment_links(doc, body)
                based = (
                    int(based_on_seq)
                    if based_on_seq is not None
                    else turn_store.get_last_read_seq(doc_id, resolved["participant_key"])
                )
                if based < 0:
                    raise ConversationTurnError(422, "based_on_seq must be >= 0.")
                row = turn_store.insert_turn_with_next_seq(
                    doc_id=doc_id,
                    speaker=resolved["speaker"],
                    participant_key=resolved["participant_key"],
                    display_name=resolved["display_name"],
                    locale=resolved["locale"],
                    body=body,
                    body_hash=body_hash,
                    based_on_seq=based,
                    source_run_id=resolved["source_run_id"],
                    idempotency_key=key,
                    idempotency_hash=idempotency_hash,
                    created_at=now_iso(),
                )
                assigned = int(row["seq"])
                try:
                    message_image_service.link(doc, assigned, actor.get("user_id"), images)
                except message_image_service.MessageImageError as exc:
                    raise ConversationTurnError(exc.status, exc.code) from exc
                if audio_id is not None:
                    try:
                        message_audio_service.link(doc, assigned, actor.get("user_id"), audio_id)
                        row["audio_id"] = audio_id
                    except VoiceError as exc:
                        raise ConversationTurnError(exc.status_code, exc.code) from exc
                previous_head = assigned - 1
                if based > previous_head:
                    raise ConversationTurnError(
                        422, f"based_on_seq {based} is ahead of head_seq {previous_head}."
                    )
                stale = turn_store.compute_stale_since(
                    doc_id, based, assigned, resolved["participant_key"]
                )
                turn_store.set_stale_since(doc_id, assigned, stale)
                participant = turn_store.touch_participant(
                    doc_id=doc_id,
                    participant_key=resolved["participant_key"],
                    kind=resolved["speaker"],
                    display_name=resolved["display_name"],
                    written_seq=assigned,
                    read_upto=based,
                    seen_at=row["created_at"],
                )
                row["stale_since_seq"] = stale
            if timing is not None:
                timing.mark("commit")
            result = {
                "ok": True,
                "doc_id": doc_id,
                "replayed": False,
                "head_seq": turn_store.current_head_seq(doc_id),
                "turn": _turn_wire(row),
                "me": _participant_wire(participant, resolved),
            }
            if actor.get("kind") == "worker":
                try:
                    from flowgate.account.identity.tokens import service as token_service
                    token = actor.get("token") or {}
                    token_service.consume(token["token_id"], token["project"], doc_id)
                except Exception:
                    _log.exception("conversation worker token consumption failed after commit")
            # Live delivery of this one turn. Both adapters go
            # through here, so a screen sees a worker's reply and a human's message
            # by the same route.  A replay never reaches this line — re-broadcasting
            # an already-delivered turn is itself the side effect idempotency forbids.
            # an AI reply of a
            # chat run moves that run's activity anchors BEFORE the turn is broadcast, so a
            # screen that re-reads activity on this turn already gets the reply anchor. The
            # port's handler does it when registered, else the in-module anchor service.
            # Neither ever fails the append.
            from flowgate.ai.invoke import chat_run_hooks
            if chat_run_hooks.registered(chat_run_hooks.ON_CONVERSATION_REPLY_APPENDED):
                token = actor.get("token") or {}
                from flowgate.flow.graph.ports import first_names_hooks
                naming_handled = actor.get("kind") == "worker"
                if naming_handled:
                    first_names_hooks.submitted(token, naming_title, doc_id, flow_title=naming_flow_title)
                naming_context = {k: token.get(k) for k in ("ai_run_id", "issued_to", "provider_id", "doc_ref")}
                chat_run_hooks.conversation_reply_appended(doc_id, {**row, "_naming_context": naming_context,
                                                                  "_naming_handled": naming_handled})
            else:
                from flowgate.interaction.chat.runtime import activity_anchor as chat_activity_anchor_service
                chat_activity_anchor_service.on_turn_appended(doc_id, row)
            if timing is not None:
                timing.mark("hooks_end")
            from flowgate.workspace.conversation.turns import events as conversation_events
            conversation_events.broadcast_turn_appended(doc, result)
            if timing is not None:
                timing.mark("broadcast_end")
            if after_commit is not None:
                try:
                    after_commit(result)
                except Exception:
                    _log.exception("conversation post-commit hook failed")
            return result
        except ConversationTurnError:
            raise
        except Exception as exc:
            last_exc = exc
            if not _is_unique_violation(exc):
                raise
            existing = turn_store.get_turn_by_idempotency_hash(doc_id, idempotency_hash)
            if existing is not None:
                if timing is not None:
                    timing.mark("replay")
                return _replay_or_conflict(doc_id, existing, body_hash, resolved, images, audio_id)
            if attempt >= SEQ_RETRY_MAX:
                break
            time.sleep(SEQ_RETRY_BACKOFF_MS[attempt] / 1000.0)
    raise ConversationTurnError(409, "Could not allocate a turn number; retry.") from last_exc


_DRY_RUN_MAX_DEFAULT = 5


def _dry_run_limit() -> int:
    """Per-token dry-run attempt limit, shared with inbox (4-6: no new chat-only env var)."""
    try:
        return int(os.environ.get("FLOWGATE_INBOX_DRYRUN_MAX", _DRY_RUN_MAX_DEFAULT))
    except (ValueError, TypeError):
        return _DRY_RUN_MAX_DEFAULT


def dry_run_append(
    *,
    doc_id: str,
    actor: dict[str, Any],
    body_raw: str,
    idempotency_key: str,
    token_rec: dict,
    body_sha256: Optional[str] = None,
    body_chars: Optional[int] = None,
    force_encoding_reason: Optional[str] = None,
    locale: str = "ko",
) -> dict:
    """Validate-only counterpart to append_turn.

    Runs the same side-effect-free validation steps append_turn does -- input shape and
    document eligibility -- but never inserts a turn, consumes the token, or broadcasts.
    Mirrors inbox_routes._maybe_dry_run: the only side effect allowed is the per-token
    dry-run counter. the earlier implementation: the encoding/fingerprint verdict is computed with
    the exact same _encoding_violation() append_turn uses, so a dry-run preview and the
    real submission never disagree.
    """
    checked_body, probe_status, probe_received = encoding_probe.split_probe(
        body_raw, encoding_probe.probe_for(str(token_rec.get("token_id") or ""))
    )
    body, _key, _body_hash, _idempotency_hash = _validate_input(checked_body, idempotency_key)
    doc = _validate_document_for_append(doc_id)
    _validate_attachment_links(doc, body)

    limit = _dry_run_limit()
    cnt = int(token_rec.get("dry_run_count") or 0)
    if cnt >= limit:
        raise ConversationTurnError(
            429, f"Dry-run limit ({limit}) reached. Submit for real or request a new token."
        )

    from flowgate.account.identity.tokens import service as token_service

    token_service.increment_dry_run(token_rec["token_id"])
    _violation = _encoding_violation(
        body_raw=body_raw,
        body_sha256=body_sha256,
        body_chars=body_chars,
        force_encoding_reason=force_encoding_reason,
        locale=locale,
        probe_status=probe_status,
        probe_received=probe_received,
        checked_body=checked_body,
    )
    _log_encoding_verdict(doc_id, actor, probe_status, _violation, dry_run=True)
    corrupted = _violation is not None
    message = _violation or (
        "Dry-run OK. Submitting this payload will register it; nothing was registered by this check."
    )
    return {
        "ok": True,
        "dry_run": True,
        "corrupted": corrupted,
        "encoding_probe": probe_status,
        "dry_run_count": cnt + 1,
        "dry_run_remaining": limit - (cnt + 1),
        "message": message,
    }


def mutate_user_turn(*, doc_id: str, seq: int, actor: dict, expected_version: int,
                     body_raw: Optional[str] = None, delete: bool = False) -> dict:
    """Session-only, author-bound CAS; keep seq and all subsequent history intact."""
    if actor.get("kind") != "session":
        raise ConversationTurnError(403, "Only the author may change a user message.")
    resolved = resolve_actor(actor)
    if type(expected_version) is not int or expected_version < 1:
        raise ConversationTurnError(422, "expected_version must be a positive integer.")
    doc = _validate_document_for_append(doc_id)
    body = "" if delete else _validate_input(body_raw, "message-edit")[0]
    with get_store().transaction():
        row = turn_store.get_turn(doc_id, seq)
        if row is None:
            raise ConversationTurnError(404, "Message not found.")
        if row["speaker"] != "user" or row["participant_key"] != resolved["participant_key"]:
            raise ConversationTurnError(403, "Only the author may change a user message.")
        if row.get("deleted_at"):
            if not delete:
                raise ConversationTurnError(409, "The message has been deleted.")
        else:
            if not delete:
                _validate_attachment_links(doc, body)
            now = now_iso()
            affected = get_store()._execute_affected(
                "UPDATE conversation_turns SET body = ?, body_hash = ?, edited_at = ?, deleted_at = ?, "
                "message_version = message_version + 1 WHERE doc_id = ? AND seq = ? "
                "AND participant_key = ? AND speaker = 'user' AND message_version = ? AND deleted_at IS NULL",
                [body, _sha256(body), now, now if delete else None, doc_id, seq,
                 resolved["participant_key"], expected_version],
            )
            if affected != 1:
                raise ConversationTurnError(409, "The message changed. Reload it before retrying.")
            if delete:
                get_store()._execute("DELETE FROM message_image_links WHERE conversation_id = ? AND seq = ?", [doc_id, seq])
            row = turn_store.get_turn(doc_id, seq)
    result = {"ok": True, "doc_id": doc_id, "head_seq": turn_store.current_head_seq(doc_id), "turn": turn_wire(row)}
    from flowgate.workspace.conversation.turns.events import broadcast_turn_appended
    broadcast_turn_appended(doc, dict(result, changed=True))
    return result
