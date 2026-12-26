"""Locale-aware catalog and availability policy for remote source help."""
from __future__ import annotations

from copy import deepcopy
import logging
from typing import Optional

from flowgate.ai.source.tools import remote_tool as remote_tool_service
from flowgate.account.identity.tokens import chat_mode
from flowgate.account.settings.system import source_mode as source_mode_service

_logger = logging.getLogger(__name__)

VERSION = "v1"
DISPLAY_ORDER = ("read", "grep", "glob", "stat", "diff", "log", "show", "merge_preview", "write", "patch", "move", "remove", "resolve_base_dirty")
READ_TOOLS = frozenset({"read", "grep", "glob", "stat", "diff", "log", "show", "merge_preview"})
WRITE_TOOLS = frozenset({"write", "patch", "move", "remove", "resolve_base_dirty"})
MUTATING_STEP_TYPES = frozenset({"TR", "TSR", "TS"})
# Only these steps may change source. TS/TSR stay in MUTATING_STEP_TYPES so their stored
# changed-files records keep showing; they no longer get write tools.
SOURCE_WRITE_STEP_TYPES = frozenset({"TR"})

# Tools that belong to ONE action scope rather than to a kind (x 0507/0492).
# `resolve_base_dirty` reads its project identity from the run token and
# `remote_tool_service._exec_resolve_base_dirty` answers 403 to any token whose
# action_scope is not `resolve_base_dirty`. Leaving it in the plain read_write list
# advertised it to every TR/TSR/TS worker, which is precisely the "handed a tool its
# live token would 403 on" break the design D-2 forbids, so the kind decides the generic
# tools and the scope adds its own on top.
SCOPE_BOUND_TOOLS: dict[str, frozenset] = {
    "resolve_base_dirty": frozenset({"resolve_base_dirty"}),
}
_SCOPE_BOUND_NAMES = frozenset(name for names in SCOPE_BOUND_TOOLS.values() for name in names)

_catalog_names = frozenset(DISPLAY_ORDER)
_executable_names = frozenset(remote_tool_service.OPS)
_available_names = _catalog_names & _executable_names
if _catalog_names != _executable_names:
    _logger.error(
        "remote tool catalog mismatch; continuing with the intersection "
        "(catalog_only=%s, executable_only=%s)",
        sorted(_catalog_names - _executable_names),
        sorted(_executable_names - _catalog_names),
    )

# The catalog text moved to the module below; every name stays importable from this module.
from flowgate.ai.source.tools.registry_catalog import (  # noqa: E402
    CAUTIONS, ERRORS, EXAMPLE_BODIES, EXAMPLE_RESPONSES, FIELDS, MENTION_LINES, NOTES, SUMMARY,
)

# ── Document attachments ───────────────────────────────────
# Document attachments appear in /help/tools but stay out of DISPLAY_ORDER,
# which mirrors the remote source operations. Workers can request an upload
# to their own card. A person approves it, and direct uploads remain console-only.
ATTACHMENT_DISPLAY_ORDER = ("attachment_list", "attachment_read", "attachment_copy", "attachment_upload_request")
ATTACHMENT_ROUTES: dict[str, tuple[str, str]] = {
    "attachment_list": ("GET", "/document/{doc_id}/attachments"),
    "attachment_read": ("GET", "/document/{doc_id}/attachments/{name}/read"),
    "attachment_copy": ("POST", "/document/{doc_id}/attachments/{name}/copy"),
    "attachment_upload_request": ("POST", "/attachment-requests"),
}
# Which effective kinds may call each operation. This is the SAME read/read_write
# judgment the worker routes themselves make (document_routes._attachment_read_kind, and
# the copy route's read_write check), so this catalog can never advertise an operation
# the server would answer 403 to — the the design D-2 rule the source tools already follow.
ATTACHMENT_KINDS: dict[str, frozenset] = {
    "attachment_list": frozenset({"read", "read_write"}),
    "attachment_read": frozenset({"read", "read_write"}),
    "attachment_copy": frozenset({"read_write"}),
    # A request changes nothing until a person approves it, so reading mode may ask too.
    "attachment_upload_request": frozenset({"read", "read_write"}),
}
ATTACHMENT_SCOPE = {
    "attachment_list": "read",
    "attachment_read": "read",
    "attachment_copy": "write",
    "attachment_upload_request": "request",
}
# Attachment operations that exist on the Console screen but are NOT on the worker
# surface at all. Named out loud so "control an attachment" gets a complete answer from
# help instead of the worker having to infer absence from silence (the earlier implementation's "unknown
# must never be answered as none", applied to the capability list itself).
ATTACHMENT_ABSENT_OPS = ("attachment_upload", "attachment_delete")

ATTACHMENT_SUMMARY = {
    "ko": {
        "attachment_list": "이 문서에 올라온 첨부파일의 목록과 크기·종류를 조회한다.",
        "attachment_read": "첨부파일 하나의 내용을 텍스트 또는 base64로 읽는다.",
        "attachment_copy": "첨부파일 하나를 내 그룹 워크트리의 소스 트리로 복사한다.",
        "attachment_upload_request": "내가 만든 파일을 플로우 첨부파일 창에서 승인해 달라고 사람에게 요청한다. 바로 응답하며 승인을 기다리지 않는다.",
        "attachment_upload": "첨부파일 직접 올리기(콘솔 화면 전용). AI는 attachment_upload_request로 승인을 요청한다.",
        "attachment_delete": "첨부파일 삭제(콘솔 화면 전용).",
    },
    "ja": {
        "attachment_list": "この文書にアップロードされた添付ファイルの一覧とサイズ・種類を取得する。",
        "attachment_read": "添付ファイル1つの内容をテキストまたはbase64で読み取る。",
        "attachment_copy": "添付ファイル1つを自分のグループワークツリーのソースツリーへコピーする。",
        "attachment_upload_request": "自分が作ったファイルをフロー添付ファイルウィンドウで承認するよう人に依頼する。すぐに応答し、承認を待たない。",
        "attachment_upload": "添付ファイルの直接アップロード(コンソール画面専用)。AIは attachment_upload_request で承認を依頼する。",
        "attachment_delete": "添付ファイルの削除(コンソール画面専用)。",
    },
    "en": {
        "attachment_list": "List the attachments uploaded to this document, with size and type.",
        "attachment_read": "Read one attachment's content as text or base64.",
        "attachment_copy": "Copy one attachment into your own group worktree's source tree.",
        "attachment_upload_request": "Ask a person to approve a file you produced in the flow attachment window. Answers at once; never wait for the decision.",
        "attachment_upload": "Upload an attachment directly (Console screen only). An AI asks with attachment_upload_request instead.",
        "attachment_delete": "Delete an attachment (Console screen only).",
    },
}

ATTACHMENT_VIEW_NOTES = {
    "ko": {
        "what": "문서 첨부파일은 위 소스 도구(/remote/*)가 아니라 문서 API로 다룹니다. operations 의 method 와 path 를 그대로 호출하세요.",
        "not_source": "첨부파일은 copy 로 복사하기 전까지 프로젝트 소스가 아닙니다. /remote/read, grep, glob 으로 찾지 마세요.",
        "permission": "권한은 소스 접근 kind 를 그대로 따릅니다: read=목록/읽기/업로드 요청, read_write=목록/읽기/복사/업로드 요청, none=사용 불가.",
        "scope": "볼 수 있는 문서는 이 토큰이 바인딩된 문서와 같은 그룹의 문서뿐입니다. 다른 그룹의 문서 첨부파일은 403 입니다.",
        "denied": "이 토큰의 소스 접근 kind={kind} 에는 허용되지 않습니다.",
        "absent": "작업 토큰에는 열려 있지 않습니다. 첨부파일을 직접 올리거나 지우는 일은 콘솔 화면에서 사람이 합니다. 파일을 첨부로 넘기려면 attachment_upload_request 로 승인을 요청하세요.",
    },
    "ja": {
        "what": "文書の添付ファイルは上のソースツール(/remote/*)ではなく文書APIで扱います。operations の method と path をそのまま呼び出してください。",
        "not_source": "添付ファイルは copy でコピーするまでプロジェクトソースではありません。/remote/read、grep、glob で探さないでください。",
        "permission": "権限はソースアクセスの kind に従います: read=一覧/読み取り/アップロード依頼、read_write=一覧/読み取り/コピー/アップロード依頼、none=利用不可。",
        "scope": "参照できるのはこのトークンがバインドされた文書と同じグループの文書だけです。他グループの文書の添付ファイルは403です。",
        "denied": "このトークンのソースアクセス kind={kind} では許可されていません。",
        "absent": "作業トークンには開放されていません。添付ファイルの直接追加・削除はコンソール画面で人が行います。ファイルを添付として渡すには attachment_upload_request で承認を依頼してください。",
    },
    "en": {
        "what": "Document attachments are handled by the document API, not by the source tools above (/remote/*). Call the method and path in operations as written.",
        "not_source": "An attachment is not project source until copy puts it there. Do not look for it through /remote/read, grep or glob.",
        "permission": "Permission follows the source-access kind exactly: read=list/read/upload request, read_write=list/read/copy/upload request, none=unavailable.",
        "scope": "You may reach the document this token is bound to and other documents in its own group. Another group's document attachments answer 403.",
        "denied": "Not allowed for this token's source-access kind={kind}.",
        "absent": "Not open to work tokens. Uploading and deleting attachments directly is done by a person on the Console screen. To hand over a file as an attachment, ask with attachment_upload_request.",
    },
}

ATTACHMENT_FIELDS: dict[str, dict[str, list]] = {
    "attachment_list": {
        "ko": [("doc_id", "string", True, None, "path", "첨부파일을 조회할 문서 ID. 경로에 넣는다.")],
        "ja": [("doc_id", "string", True, None, "path", "添付ファイルを取得する文書ID。パスに入れる。")],
        "en": [("doc_id", "string", True, None, "path", "Id of the document whose attachments are listed; goes in the path.")],
    },
    "attachment_read": {
        "ko": [
            ("doc_id", "string", True, None, "path", "첨부파일이 달린 문서 ID."),
            ("name", "string", True, None, "path", "읽을 첨부파일 이름. 목록의 filename 을 그대로 쓴다."),
            ("mode", "string", False, "auto", "query", "auto=내용을 보고 판단 / text=텍스트로 강제 / base64=바이너리로 강제."),
            ("encoding", "string", False, "utf-8", "query", "텍스트로 디코딩할 인코딩."),
        ],
        "ja": [
            ("doc_id", "string", True, None, "path", "添付ファイルが付いている文書ID。"),
            ("name", "string", True, None, "path", "読み取る添付ファイル名。一覧の filename をそのまま使う。"),
            ("mode", "string", False, "auto", "query", "auto=内容から判定 / text=テキスト強制 / base64=バイナリ強制。"),
            ("encoding", "string", False, "utf-8", "query", "テキストとしてデコードするエンコーディング。"),
        ],
        "en": [
            ("doc_id", "string", True, None, "path", "Id of the document the attachment belongs to."),
            ("name", "string", True, None, "path", "Attachment name to read; use the filename from the list."),
            ("mode", "string", False, "auto", "query", "auto=decide from content / text=force text / base64=force binary."),
            ("encoding", "string", False, "utf-8", "query", "Charset used to decode as text."),
        ],
    },
    "attachment_copy": {
        "ko": [
            ("doc_id", "string", True, None, "path", "첨부파일이 달린 문서 ID."),
            ("name", "string", True, None, "path", "복사할 첨부파일 이름."),
            ("target_path", "string", True, None, "body", "소스 루트 기준 상대 POSIX 경로. 절대경로와 '..' 금지. 목적지 루트는 언제나 이 토큰 자신의 그룹 워크트리이며 요청으로 바꿀 수 없다."),
        ],
        "ja": [
            ("doc_id", "string", True, None, "path", "添付ファイルが付いている文書ID。"),
            ("name", "string", True, None, "path", "コピーする添付ファイル名。"),
            ("target_path", "string", True, None, "body", "ソースルートからの相対POSIXパス。絶対パスと '..' は禁止。コピー先ルートは常にこのトークン自身のグループワークツリーであり、リクエストでは変更できない。"),
        ],
        "en": [
            ("doc_id", "string", True, None, "path", "Id of the document the attachment belongs to."),
            ("name", "string", True, None, "path", "Attachment name to copy."),
            ("target_path", "string", True, None, "body", "Source-root-relative POSIX path. Absolute paths and '..' are forbidden. The destination root is always this token's own group worktree and the request cannot steer it elsewhere."),
        ],
    },
}

ATTACHMENT_FIELDS["attachment_upload_request"] = {
    "ko": [
        ("file", "file", True, None, "multipart", "올릴 파일(내 실행 환경에서 만든 파일). 요청 하나에 파일 하나."),
        ("meta", "string(JSON)", False, None, "multipart",
         '{"filename": "제안할 첨부 이름", "note": "무슨 파일인지 한 줄"}. 대상은 언제나 이 토큰의 카드 문서이며 바꿀 수 없다.'),
    ],
    "ja": [
        ("file", "file", True, None, "multipart", "アップロードするファイル(自分の実行環境で作ったもの)。1リクエストに1ファイル。"),
        ("meta", "string(JSON)", False, None, "multipart",
         '{"filename": "提案する添付名", "note": "何のファイルかを1行で"}。対象は常にこのトークンのカード文書で、変更できない。'),
    ],
    "en": [
        ("file", "file", True, None, "multipart", "The file to hand over (made in your own environment). One file per request."),
        ("meta", "string(JSON)", False, None, "multipart",
         '{"filename": "attachment name to propose", "note": "one line on what it is"}. The target is always the card document of this token.'),
    ],
}

ATTACHMENT_ERRORS: dict[str, dict[str, list]] = {
    "attachment_list": {
        "ko": [(403, "forbidden", "이 토큰이 그 문서 범위 밖이거나 소스 접근 kind 가 none 이다."),
               (404, "not_found", "그 doc_id 의 문서가 없다."),
               (422, "invalid_request", "doc_id 형식이 잘못됐다.")],
        "ja": [(403, "forbidden", "このトークンがその文書のスコープ外か、ソースアクセスの kind が none。"),
               (404, "not_found", "その doc_id の文書が存在しない。"),
               (422, "invalid_request", "doc_id の形式が正しくない。")],
        "en": [(403, "forbidden", "This token is outside the document's scope, or its source-access kind is none."),
               (404, "not_found", "No document with that doc_id."),
               (422, "invalid_request", "The doc_id has an invalid form.")],
    },
    "attachment_read": {
        "ko": [(403, "forbidden", "이 토큰이 그 문서 범위 밖이거나 소스 접근 kind 가 none 이다."),
               (404, "ATTACHMENT_NOT_FOUND", "그 이름의 첨부파일이 이 문서에 없다."),
               (413, "READ_TOO_LARGE", "첨부파일이 읽기 상한을 넘는다. 내용을 잘라 주지 않고 읽기 자체를 거부한다."),
               (415, "INVALID_TEXT_ENCODING", "mode=text 인데 요청한 인코딩으로 디코딩할 수 없다."),
               (422, "INVALID_REQUEST", "mode 또는 encoding 값이 잘못됐다.")],
        "ja": [(403, "forbidden", "このトークンがその文書のスコープ外か、ソースアクセスの kind が none。"),
               (404, "ATTACHMENT_NOT_FOUND", "その名前の添付ファイルがこの文書に存在しない。"),
               (413, "READ_TOO_LARGE", "添付ファイルが読み取り上限を超える。内容を切り詰めず読み取り自体を拒否する。"),
               (415, "INVALID_TEXT_ENCODING", "mode=text だが要求されたエンコーディングでデコードできない。"),
               (422, "INVALID_REQUEST", "mode または encoding の値が正しくない。")],
        "en": [(403, "forbidden", "This token is outside the document's scope, or its source-access kind is none."),
               (404, "ATTACHMENT_NOT_FOUND", "This document has no attachment with that name."),
               (413, "READ_TOO_LARGE", "The attachment exceeds the read ceiling; the read is refused rather than truncated."),
               (415, "INVALID_TEXT_ENCODING", "mode=text but the content cannot be decoded with the requested encoding."),
               (422, "INVALID_REQUEST", "The mode or encoding value is invalid.")],
    },
    "attachment_copy": {
        "ko": [(403, "forbidden", "소스 접근 kind 가 read_write 가 아니거나, 그룹에 묶이지 않은 토큰이거나, 문서 범위 밖이다."),
               (400, "INVALID_PATH", "target_path 가 절대경로거나 '..' 를 포함하거나 소스 루트를 벗어난다."),
               (409, "TARGET_EXISTS", "그 경로에 파일이 이미 있다. 덮어쓰지 않는다."),
               (409, "DOCUMENT_NOT_MUTABLE", "다른 실행이 그룹을 잠그고 있거나 문서가 읽기 전용이다."),
               (422, "INVALID_REQUEST", "target_path 가 비어 있다.")],
        "ja": [(403, "forbidden", "ソースアクセスの kind が read_write でない、グループに紐づかないトークン、または文書のスコープ外。"),
               (400, "INVALID_PATH", "target_path が絶対パス、'..' を含む、またはソースルート外。"),
               (409, "TARGET_EXISTS", "そのパスにファイルが既に存在する。上書きしない。"),
               (409, "DOCUMENT_NOT_MUTABLE", "他の実行がグループをロックしているか、文書が読み取り専用。"),
               (422, "INVALID_REQUEST", "target_path が空。")],
        "en": [(403, "forbidden", "The source-access kind is not read_write, the token has no group binding, or the document is out of scope."),
               (400, "INVALID_PATH", "target_path is absolute, contains '..', or escapes the source root."),
               (409, "TARGET_EXISTS", "A file already exists at that path; copy never overwrites."),
               (409, "DOCUMENT_NOT_MUTABLE", "Another run holds the group lock, or the document is read-only."),
               (422, "INVALID_REQUEST", "target_path is empty.")],
    },
}

ATTACHMENT_ERRORS["attachment_upload_request"] = {
    locale: [
        (401, "attachment_request_unauthorized", text[0]),
        (403, "attachment_request_forbidden", text[1]),
        (409, "attachment_request_run_finished", text[2]),
        (413, "attachment_request_too_large", text[3]),
        (422, "attachment_request_extension_blocked", text[4]),
        (429, "attachment_request_pending_limit", text[5]),
    ]
    for locale, text in (
        ("ko", ("살아 있는 실행의 토큰이 아니다.", "소스 접근 kind 가 none 이거나 카드/채팅 실행이 아니다.",
                "실행이 이미 끝났다. 요청은 살아 있는 실행에서만 보낸다.", "파일이 설정된 크기 상한을 넘는다.",
                "이 프로젝트에서 막아 둔 확장자다.", "이 카드의 대기 요청 수나 이 실행의 요청 수 상한에 닿았다.")),
        ("ja", ("生きている実行のトークンではない。", "ソースアクセスの kind が none、またはカード/チャット実行ではない。",
                "実行は既に終わった。依頼は生きている実行からのみ送る。", "ファイルが設定されたサイズ上限を超える。",
                "このプロジェクトで禁止された拡張子。", "このカードの待機依頼数、またはこの実行の依頼数の上限に達した。")),
        ("en", ("Not the token of a live run.", "The source-access kind is none, or this is not a card/chat run.",
                "The run already ended; requests come from a live run only.", "The file exceeds the configured size limit.",
                "This extension is blocked in this project.", "This card's waiting requests or this run's requests hit their limit.")),
    )
}

ATTACHMENT_CAUTIONS: dict[str, dict[str, list]] = {
    "attachment_list": {
        "ko": ["빈 배열은 '첨부파일 없음'을 확정한 답이다. 조회가 실패하면 빈 배열이 아니라 오류가 온다.",
               "GET /document/{doc_id} 응답의 attachments 필드로도 같은 목록을 받는다. 내용은 들어 있지 않다."],
        "ja": ["空配列は「添付ファイルなし」を確定した答え。取得に失敗した場合は空配列ではなくエラーが返る。",
               "GET /document/{doc_id} のレスポンスの attachments フィールドでも同じ一覧が得られる。内容は含まれない。"],
        "en": ["An empty array is a confirmed 'no attachments', not a shrug: a failed lookup returns an error instead.",
               "The same list arrives in the attachments field of GET /document/{doc_id}. It never carries content."],
    },
    "attachment_read": {
        "ko": ["내용은 절대 잘리지 않는다. 상한을 넘으면 413 으로 읽기 자체가 거부된다.",
               "kind=binary 면 content 는 base64 다. kind=text 면 그대로 쓸 수 있는 문자열이다.",
               "읽었다고 소스가 되지 않는다. 소스로 쓰려면 attachment_copy 로 복사한다."],
        "ja": ["内容は決して切り詰められない。上限を超えると413で読み取り自体が拒否される。",
               "kind=binary なら content は base64。kind=text ならそのまま使える文字列。",
               "読んでもソースにはならない。ソースとして使うには attachment_copy でコピーする。"],
        "en": ["Content is never truncated: past the ceiling the read itself is refused with 413.",
               "kind=binary means content is base64; kind=text means it is directly usable text.",
               "Reading does not make it source. To work on it as source, copy it with attachment_copy."],
    },
    "attachment_copy": {
        "ko": ["복사 목적지 루트는 언제나 이 토큰 자신의 그룹 워크트리다. 요청으로 다른 곳을 가리킬 수 없다.",
               "복사된 파일은 보통의 소스 변경이다. 작업 레포트의 '## 변경 파일' 절에 반드시 적는다.",
               "이미 있는 파일은 덮어쓰지 않고 409 다. 바꿔 쓰려면 소스 도구 write/patch 를 쓴다."],
        "ja": ["コピー先ルートは常にこのトークン自身のグループワークツリー。リクエストで別の場所を指すことはできない。",
               "コピーされたファイルは通常のソース変更。作業レポートの変更ファイル節に必ず記載する。",
               "既存ファイルは上書きせず409。書き換えるにはソースツールの write/patch を使う。"],
        "en": ["The destination root is always this token's own group worktree; the request cannot point anywhere else.",
               "A copied file is an ordinary source change. List it in the task report's changed-files section.",
               "An existing file is never overwritten — it answers 409. Use the write/patch source tools to change it."],
    },
}

ATTACHMENT_CAUTIONS["attachment_upload_request"] = {
    "ko": ["바로 status=pending 으로 응답한다. 사람의 승인/반려를 기다리지 말고 같은 파일을 다시 보내지도 말고 작업을 계속한다.",
           "사람이 승인하기 전에는 아무 문서에도 첨부되지 않는다. 결정은 실행이 끝난 뒤에 올 수도 있다. 작업 레포트에 요청한 파일을 적는다.",
           "대상은 이 토큰의 카드(노드)의 문서다. 다른 카드나 문서를 지정할 수 없다."],
    "ja": ["すぐに status=pending で応答する。人の承認/却下を待たず、同じファイルを再送せず作業を続ける。",
           "人が承認するまでどの文書にも添付されない。決定は実行終了後に来ることもある。作業レポートに依頼したファイルを書く。",
           "対象はこのトークンのカード(ノード)の文書。他のカードや文書は指定できない。"],
    "en": ["Answers at once with status=pending. Do not wait for the approval and do not resend the same file; keep working.",
           "Nothing is attached until a person approves it; the decision may come after your run ends. List the requested file in your report.",
           "The target is the card (node) document of this token; no other card or document can be chosen."],
}

ATTACHMENT_EXAMPLE_BODIES = {
    "attachment_copy": {"target_path": "assets/schema.json"},
}
ATTACHMENT_EXAMPLE_RESPONSES = {
    "attachment_list": {"ok": True, "doc_id": "flowgate.default.0523.0005-TR", "attachments": [{"filename": "schema.json", "size": 12345, "content_type": "application/json", "uploaded_at": "2026-09-04T09:14:30+09:00"}], "count": 1},
    "attachment_read": {"ok": True, "doc_id": "flowgate.default.0523.0005-TR", "attachment": {"filename": "schema.json", "size": 12345, "content_type": "application/json"}, "kind": "text", "encoding": "utf-8", "content_encoding": "identity", "content": "{\n  \"title\": \"...\"\n}", "truncated": False},
    "attachment_copy": {"ok": True, "doc_id": "flowgate.default.0523.0005-TR", "filename": "schema.json", "destination": {"project_id": "flowgate", "group_id": "flowgate.default.0523", "target_path": "assets/schema.json", "path_base": "source"}, "size": 12345, "content_sha256": "0123456789abcdef", "copied_at": "2026-09-04T09:20:00+09:00"},
    "attachment_upload_request": {"ok": True, "request_id": "aur_0123456789abcdef01234567", "status": "pending", "filename": "report.md", "size": 2048, "content_sha256": "0123456789abcdef", "target": {"flow_id": "flowgate.default.0523", "node_key": "n_1", "doc_id": "flowgate.default.0523.0005-TR", "title": "Report"}, "expires_at": "2026-09-11T09:20:00+09:00", "message": "Stored and waiting for a person's approval ..."},
}


def attachment_names(kind: str) -> list[str]:
    """Attachment operation names this kind may actually call, in display order."""
    return [name for name in ATTACHMENT_DISPLAY_ORDER if kind in ATTACHMENT_KINDS[name]]


def attachment_entry(name: str, locale: str, base_url: str) -> dict:
    """One catalog row, in the same shape a ``tools`` row has, plus the full URL.

    Same keys as the source-tool rows (name/method/path/scope/summary) so a worker that
    already parses ``tools`` can read this list with the same code; ``url`` is added
    because these paths carry {doc_id}/{name} placeholders rather than a fixed op path.
    """
    method, path = ATTACHMENT_ROUTES[name]
    return {
        "name": name,
        "method": method,
        "path": path,
        "url": f"{base_url}{path}",
        "scope": ATTACHMENT_SCOPE[name],
        "summary": ATTACHMENT_SUMMARY[locale][name],
    }


def attachment_view(kind: str, locale: str, base_url: str) -> dict:
    """The document-attachment half of "which file operations do I have?".

    ``operations`` carries only what this kind may actually call, the same the design D-2 rule
    the source-tool list follows. ``denied`` and ``absent`` then say out loud what is NOT
    callable and why, so an empty or short ``operations`` list can never be read as
    "attachments cannot be reached from here" — the wrong conclusion this block exists to
    prevent (rejections of 2026-09-04).
    """
    text = ATTACHMENT_VIEW_NOTES[locale]
    allowed = attachment_names(kind)
    return {
        "kind": kind,
        "available": bool(allowed),
        "operations": [attachment_entry(name, locale, base_url) for name in allowed],
        "denied": [
            {"name": name, "summary": ATTACHMENT_SUMMARY[locale][name],
             "reason": text["denied"].format(kind=kind)}
            for name in ATTACHMENT_DISPLAY_ORDER if name not in allowed
        ],
        "absent": [
            {"name": name, "summary": ATTACHMENT_SUMMARY[locale][name], "reason": text["absent"]}
            for name in ATTACHMENT_ABSENT_OPS
        ],
        "detail_url": f"{base_url}/help/tools/{{name}}",
        "help_item_url": f"{base_url}/help/items/attachments/read",
        "notes": [text["what"], text["not_source"], text["permission"], text["scope"]],
    }


def attachment_request_fields(name: str, locale: str) -> list[dict]:
    return [
        {"name": n, "type": t, "required": required, "default": default,
         "in": where, "description": description}
        for n, t, required, default, where, description in ATTACHMENT_FIELDS[name][locale]
    ]


def build_attachment_detail(name: str, locale: str, base_url: str) -> dict:
    """One localized attachment-operation block, shaped like ``build_tool_detail``."""
    method, path = ATTACHMENT_ROUTES[name]
    example_request: dict = {
        "method": method,
        "url": f"{base_url}{path}",
        "headers": {"Authorization": "Bearer <YOUR_TOKEN>"},
    }
    if name in ATTACHMENT_EXAMPLE_BODIES:
        example_request["headers"]["Content-Type"] = "application/json"
        example_request["body"] = deepcopy(ATTACHMENT_EXAMPLE_BODIES[name])
    elif name == "attachment_upload_request":
        example_request["headers"]["Content-Type"] = "multipart/form-data"
        example_request["form"] = {"file": "@report.md", "meta": '{"filename": "report.md", "note": "weekly report"}'}
    return {
        "name": name,
        "method": method,
        "path": path,
        "scope": ATTACHMENT_SCOPE[name],
        "summary": ATTACHMENT_SUMMARY[locale][name],
        "request_fields": attachment_request_fields(name, locale),
        "example_request": example_request,
        "example_response": deepcopy(ATTACHMENT_EXAMPLE_RESPONSES[name]),
        "errors": [{"http_status": status, "code": code, "when": when}
                   for status, code, when in ATTACHMENT_ERRORS[name][locale]],
        "cautions": list(ATTACHMENT_CAUTIONS[name][locale]),
    }


def attachment_detail_notes(name: str, locale: str) -> list[str]:
    text = ATTACHMENT_VIEW_NOTES[locale]
    keys = ["what", "not_source", "permission", "scope"]
    if name == "attachment_copy":
        return [text[key] for key in keys] + [NOTES[locale]["report_changes"]]
    return [text[key] for key in keys]


def tool_names(kind: str, action_scope: Optional[str] = None) -> list[str]:
    """Tool names for a kind, in display order.

    ``action_scope`` only ever ADDS the scope-bound tools of `SCOPE_BOUND_TOOLS`; it
    can never widen a kind. Omitting it therefore stays the conservative answer (the
    generic tool set), which is what a caller holding no scope should advertise.
    """
    scoped = SCOPE_BOUND_TOOLS.get(action_scope or "", frozenset())
    if kind == "read_write":
        return [name for name in DISPLAY_ORDER
                if name in _available_names
                and (name not in _SCOPE_BOUND_NAMES or name in scoped)]
    if kind == "read":
        return [name for name in DISPLAY_ORDER if name in READ_TOOLS and name in _available_names]
    return []


_tool_names = tool_names


def kind_for_step(
    action_scope: Optional[str],
    step_type: Optional[str] = None,
    lookup_failed: bool = False,
) -> tuple[str, Optional[str]]:
    """The one kind judgment, source mode NOT applied.

    Callers that already know the step type (the mention builders, which are building the
    mention *for* that step) pass it directly; callers holding only a token go through
    ``kind_for_token``. Source mode gates advertising only, never permission,
    so it is layered on top by ``resolve_registry`` rather than folded in here.

    A failed step lookup is always demoted to ``read`` — advertising narrower than reality
    costs an unused tool, advertising wider hands the worker a 403.
    """
    if action_scope in {"review", "workflow_decide", "chat", "resolve_conflict"}:
        return "read", None
    if action_scope == "resolve_base_dirty":
        return "read_write", None
    if action_scope not in {"new", "edit"}:
        return "none", "token_scope_none"
    if lookup_failed:
        return "read", "step_lookup_failed"
    if step_type in SOURCE_WRITE_STEP_TYPES:
        return "read_write", None
    return "read", None


def kind_for_token(token_rec: dict) -> tuple[str, Optional[str]]:
    """``kind_for_step`` for a caller that holds a token but not its step type.

    a chat (CH) token's kind is decided from its own fixed
    ``source_access`` column when that column is set to a real value --
    never from ``kind_for_step``'s scope/step-type table, which has no notion of a
    per-user source-access setting. ``None``/legacy/damaged falls through to the
    existing ``kind_for_step`` fallback below, which already answers ``read`` for
    ``action_scope == "chat"``. This never widens a non-chat token: the extra branch
    only matches when action_scope is exactly "chat". A chat token narrowed since its issue
    (``tokens.chat_mode``) answers ``read``.
    """
    action_scope = token_rec.get("action_scope")
    source_access = token_rec.get("source_access")
    if action_scope == "chat" and source_access in ("read", "read_write"):
        return chat_mode.source_access(token_rec), None
    step_type: Optional[str] = None
    lookup_failed = False
    if action_scope in {"new", "edit"}:
        step_type, lookup_failed = remote_tool_service._worker_token_step_type_result(token_rec)
    return kind_for_step(action_scope, step_type, lookup_failed)


# what a chat token may do with FlowGate commands.
COMMAND_ACCESS_EDIT = "edit"          # read_write token (edit, or an edit_once that won its claim)
COMMAND_ACCESS_EXECUTE = "execute"    # execute-mode token: commands only, source stays read


def command_access_for_token(token_rec: Optional[dict]) -> Optional[str]:
    """The command capability fixed on a chat token: ``edit`` | ``execute`` | None.

    ``edit`` is exactly ``kind_for_token == read_write`` (the 0180 rule). ``execute`` is a
    separate capability (``tokens.command_access``) that only ever rides on a
    ``source_access == "read"`` chat token, so it never widens source or document access:
    every source/document gate keeps reading ``kind_for_token`` and sees ``read``. Anything
    else -- non-chat, legacy, damaged, or a combination no issue path writes -- is None.
    """
    if not token_rec or token_rec.get("action_scope") != "chat":
        return None
    if kind_for_token(token_rec)[0] == "read_write":
        return COMMAND_ACCESS_EDIT
    return COMMAND_ACCESS_EXECUTE if chat_mode.command_access(token_rec) else None


def _list_notes(kind: str, locale: str, reason: Optional[str], user_jwt: bool) -> list[str]:
    notes = NOTES[locale]
    if kind == "read_write":
        keys = ("path_rule", "auth_rule", "no_disk_edit", "scratch_rule", "report_changes",
                "attachments", "see_detail")
    elif kind == "read":
        keys = ("path_rule", "auth_rule", "no_disk_edit", "read_only", "attachments", "see_detail")
    elif user_jwt:
        # A console user JWT is a person on the Console screen, which manages attachments
        # through its own /documents/... API. The worker attachment note would misdescribe
        # what that caller may do, so this branch deliberately does not carry it.
        keys = ("none_user",)
    elif reason == "source_mode_local":
        keys = ("none_local", "attachments_none")
    else:
        keys = ("none_scope", "attachments_none")
    return [notes[key] for key in keys]


def resolve_registry(token_rec: dict, project: Optional[str], locale: str) -> dict:
    """Return the effective kind, source mode, catalog entries, and list notes."""
    kind, reason = kind_for_token(token_rec)

    user_jwt = bool(token_rec.get("_is_user_jwt"))
    source_mode: Optional[str] = None
    if project:
        try:
            source_mode = source_mode_service.resolve_effective_mode(project)
        except Exception:
            source_mode = "remote"
        if source_mode != "remote":
            kind = "none"
            reason = "source_mode_local"
    elif user_jwt:
        reason = None

    tools = [
        {"name": name, "method": "POST", "path": f"/remote/{name}",
         "scope": remote_tool_service.OP_SCOPE[name], "summary": SUMMARY[locale][name]}
        for name in tool_names(kind, token_rec.get("action_scope"))
    ]
    return {
        "kind": kind,
        "source_mode": source_mode,
        "reason": reason,
        "tools": tools,
        "notes": _list_notes(kind, locale, reason, user_jwt),
    }


def items_view_notes(registry: dict, locale: str) -> list[str]:
    """``resolve_registry`` notes, re-pointed at the /help/items address.

    The 0372 help catalog serves the same tool list under a second path. Only the
    "where the per-tool detail lives" line differs, so it is swapped here rather
    than the note list being written out a second time — two copies would drift
    the moment one of the other notes changes.
    """
    notes = NOTES[locale]
    return [notes["see_detail_items"] if note == notes["see_detail"] else note
            for note in registry.get("notes", [])]


def _request_fields(name: str, locale: str) -> list[dict]:
    fields = [
        {"name": n, "type": t, "required": required, "default": default, "description": description}
        for n, t, required, default, description in FIELDS[name][locale]
    ]
    if name in {"read", "grep", "glob", "stat"}:
        descriptions = {
            "ko": "선택적 커밋 ref. 생략 또는 null이면 working tree(미커밋 변경 포함), 지정하면 committed tree를 읽는다. merge_preview가 반환한 head/target_sha/merge_base/merge_tree를 그대로 이 ref에 쓸 수 있다.",
            "ja": "任意のcommit ref。省略またはnullはworking tree(未commit変更を含む)、指定時はcommitted treeを読む。merge_previewが返すhead/target_sha/merge_base/merge_treeをそのままこのrefに使える。",
            "en": "Optional committed-tree ref. Omit or send null for the working tree (including uncommitted changes); specify it to read a committed tree. The head/target_sha/merge_base/merge_tree values returned by merge_preview can be passed here directly.",
        }
        fields.append({"name": "ref", "type": "string", "required": False, "default": None, "description": descriptions[locale]})
    return fields


def _errors(name: str, locale: str) -> list[dict]:
    return [{"http_status": status, "code": code, "when": when}
            for status, code, when in ERRORS[name][locale]]


def build_tool_detail(name: str, locale: str, base_url: str) -> dict:
    """Build one localized tool block. ``name`` must be in ``OPS``."""
    return {
        "name": name,
        "method": "POST",
        "path": f"/remote/{name}",
        "scope": remote_tool_service.OP_SCOPE[name],
        "summary": SUMMARY[locale][name],
        "request_fields": _request_fields(name, locale),
        "example_request": {
            "method": "POST",
            "url": f"{base_url}/remote/{name}",
            "headers": {"Authorization": "Bearer <YOUR_TOKEN>", "Content-Type": "application/json"},
            "body": deepcopy(EXAMPLE_BODIES[name]),
        },
        "example_response": deepcopy(EXAMPLE_RESPONSES[name]),
        "errors": _errors(name, locale),
        "cautions": list(CAUTIONS[name][locale]),
    }


def detail_notes(name: str, locale: str) -> list[str]:
    keys = ["path_rule", "auth_rule", "no_disk_edit"]
    if name in WRITE_TOOLS:
        keys.extend(("scratch_rule", "report_changes"))
    return [NOTES[locale][key] for key in keys]


resolve = resolve_registry
get_tool_detail = build_tool_detail
