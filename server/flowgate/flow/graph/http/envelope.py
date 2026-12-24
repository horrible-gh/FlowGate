"""response envelopes and request context for the Graph API."""
from __future__ import annotations

import logging
import re
import secrets
from datetime import datetime, timezone
from typing import Callable, Optional

from fastapi import Request
from fastapi.responses import JSONResponse

from flowgate.flow.graph.engine.errors import FlowLockTimeout, GraphApiError

from flowgate.flow.graph.http.graph_messages import fill_issue_messages, RUN_EDIT_MESSAGES
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.ai.source.auth_outbound import verify_bearer

_log = logging.getLogger(__name__)

CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
READ_PERMISSION = "project.document.read"
WRITE_PERMISSION = "project.document.update"

_MESSAGES = {
    "document_storage_unwritable": {
        "ko": "문서 저장소에 쓸 수 없어 저장하지 못했습니다. 잠시 뒤 다시 시도하거나 운영자에게 알리세요.",
        "en": "The document storage could not be written, so nothing was saved. Try again later or tell an operator.",
        "ja": "文書ストレージに書き込めないため保存できませんでした。しばらくしてから再試行するか、運用者にお知らせください。",
    },
    "unauthorized": {"ko": "인증이 필요합니다.", "en": "Authentication is required.", "ja": "認証が必要です。"},
    "token_kind_not_allowed": {
        "ko": "작업 토큰으로는 이 API를 호출할 수 없습니다.",
        "en": "A worker token cannot call this API.",
        "ja": "作業トークンではこの API を呼び出せません。",
    },
    "flow_access_denied": {
        "ko": "이 플로우에 대한 권한이 없습니다.",
        "en": "You do not have permission for this flow.",
        "ja": "このフローへの権限がありません。",
    },
    "project_access_denied": {
        "ko": "이 프로젝트에 대한 권한이 없습니다.",
        "en": "You do not have permission for this project.",
        "ja": "このプロジェクトへの権限がありません。",
    },
    "flow_not_found": {"ko": "Flow를 찾을 수 없습니다.", "en": "Flow not found.", "ja": "フローが見つかりません。"},
    "draft_not_found": {
        "ko": "편집 중인 초안이 없습니다.", "en": "There is no draft being edited.", "ja": "編集中の下書きがありません。",
    },
    "flow_disposed": {
        "ko": "폐기된 Flow는 변경할 수 없습니다.", "en": "A disposed flow cannot be changed.", "ja": "破棄されたフローは変更できません。",
    },
    "invalid_request": {
        "ko": "요청 형식이 올바르지 않습니다.", "en": "The request is malformed.", "ja": "リクエストの形式が正しくありません。",
    },
    "empty_layout": {
        "ko": "저장할 좌표나 화면 위치가 없습니다.",
        "en": "There are no positions or viewport to save.",
        "ja": "保存する座標や表示位置がありません。",
    },
    "internal_error": {
        "ko": "처리 중 오류가 발생했습니다.", "en": "An error occurred while processing.", "ja": "処理中にエラーが発生しました。",
    },
    "flow_owned_by_v01": {
        "ko": "이 Flow는 v0.1 엔진이 담당합니다. Graph 초안을 편집하거나 확정할 수 없습니다.",
        "en": "This flow is owned by the v0.1 engine. Its Graph draft cannot be edited or confirmed.",
        "ja": "このフローは v0.1 エンジンの担当です。Graph の下書きを編集・確定できません。",
    },
    "flow_ownership_conflict": {
        "ko": "Graph 배정과 v0.1 시퀀스가 함께 있는 Flow입니다. 운영자 정리가 필요합니다.",
        "en": "This flow has both a Graph assignment and a v0.1 sequence. An operator must resolve it.",
        "ja": "Graph 割り当てと v0.1 シーケンスが両方あるフローです。運用者による整理が必要です。",
    },
    "draft_version_conflict": {
        "ko": "다른 사용자가 초안을 먼저 저장했습니다. 다시 불러온 뒤 편집하세요.",
        "en": "Someone saved the draft first. Reload it and edit again.",
        "ja": "他のユーザーが先に下書きを保存しました。読み込み直してから編集してください。",
    },
    "revision_conflict": {
        "ko": "초안의 기준 개정이 최신이 아닙니다.",
        "en": "The draft is not based on the latest revision.",
        "ja": "下書きの基準リビジョンが最新ではありません。",
    },
    "revision_not_found": {
        "ko": "확정 개정을 찾을 수 없습니다.", "en": "Revision not found.", "ja": "確定リビジョンが見つかりません。",
    },
    "graph_validation_failed": {
        "ko": "그래프를 확정할 수 없습니다. 문제 {count}건을 확인하세요.",
        "en": "The graph cannot be confirmed. Check the {count} problem(s).",
        "ja": "グラフを確定できません。問題 {count} 件を確認してください。",
    },
    "flow_unassigned": {
        "ko": "확정된 Graph 개정이 없는 Flow는 실행할 수 없습니다.",
        "en": "A flow without a confirmed Graph revision cannot be run.",
        "ja": "確定した Graph リビジョンがないフローは実行できません。",
    },
    "run_not_found": {"ko": "실행을 찾을 수 없습니다.", "en": "Run not found.", "ja": "実行が見つかりません。"},
    "run_already_active": {
        "ko": "이미 진행 중인 실행이 있습니다.", "en": "A run is already in progress.", "ja": "すでに進行中の実行があります。",
    },
    "run_not_running": {
        "ko": "진행 중인 실행이 아닙니다.", "en": "The run is not running.", "ja": "進行中の実行ではありません。",
    },
    "run_not_stopped": {
        "ko": "정지된 실행이 아닙니다.", "en": "The run is not stopped.", "ja": "停止中の実行ではありません。",
    },
    "run_policy_undecided": {
        "ko": "실행 규칙이 아직 정해지지 않아 실행을 시작할 수 없습니다.",
        "en": "The run cannot start because its execution rules are not decided yet.",
        "ja": "実行ルールがまだ決まっていないため、実行を開始できません。",
    },
    "gate_policy_undecided": {
        "ko": "confirm 카드의 실행 의미가 아직 정해지지 않았습니다.",
        "en": "What the confirm card does in a run is not decided yet.",
        "ja": "confirm カードの実行上の意味がまだ決まっていません。",
    },
    "node_not_open": {
        "ko": "열린 게이트 노드가 아닙니다.", "en": "The gate node is not open.", "ja": "開いているゲートノードではありません。",
    },
    "node_not_gate": {
        "ko": "게이트 노드가 아닙니다.", "en": "The node is not a gate node.", "ja": "ゲートノードではありません。",
    },
    "root_binding_lost": {
        "ko": "시작 노드에 결합된 기존 문서가 삭제되어 실행할 수 없습니다. 운영자 확인이 필요합니다.",
        "en": "The document bound to the start node was deleted, so the flow cannot run. An operator must check it.",
        "ja": "開始ノードに結合された既存文書が削除されたため実行できません。運用者の確認が必要です。",
    },
    "feature_not_enabled": {
        "ko": "이 기능은 아직 열리지 않았습니다.", "en": "This feature is not enabled yet.", "ja": "この機能はまだ有効ではありません。",
    },
    # T-B4b — the card title save.
    "title_empty": {"ko": "제목을 입력하세요.", "en": "Enter a title.", "ja": "タイトルを入力してください。"},
    "title_too_long": {
        "ko": "제목은 30자 이하여야 합니다.", "en": "A title must be 30 characters or fewer.",
        "ja": "タイトルは30文字以内にしてください。",
    },
    "node_not_found": {"ko": "카드를 찾을 수 없습니다.", "en": "Card not found.", "ja": "カードが見つかりません。"},
    "node_title_not_supported": {
        "ko": "이 카드는 제목을 따로 정할 수 없습니다.", "en": "This card cannot have a separate title.",
        "ja": "このカードはタイトルを個別に設定できません。",
    },
    "node_title_not_editable": {
        "ko": "지금은 이 카드의 제목을 바꿀 수 없습니다.", "en": "The title of this card cannot be changed now.",
        "ja": "現在このカードのタイトルは変更できません。",
    },
    "node_title_locked": {
        "ko": "실행 중인 카드의 제목은 바꿀 수 없습니다.", "en": "The title of a running card cannot be changed.",
        "ja": "実行中のカードのタイトルは変更できません。",
    },
    # Subflow cards.
    "subflow_not_found": {
        "ko": "서브플로우를 찾을 수 없습니다.", "en": "The subflow could not be found.",
        "ja": "サブフローが見つかりません。",
    },
    "subflow_not_ready": {
        "ko": "앞 카드가 끝나지 않았거나 요구 카드에서 이어지지 않아 이 서브플로우만 실행할 수 없습니다.",
        "en": "This subflow cannot run by itself yet: a card before it is not done, or no arrow leads to it from the "
              "requirement.",
        "ja": "前のカードが終わっていないか、要求カードからつながっていないため、このサブフローだけを実行できません。",
    },
    "subflow_nested": {
        "ko": "서브플로우 안에는 서브플로우를 놓을 수 없습니다.", "en": "A subflow cannot be placed inside a subflow.",
        "ja": "サブフローの中にサブフローは置けません。",
    },
    "subflow_link_crosses": {
        "ko": "메인의 카드와 서브플로우 안의 카드는 직접 이을 수 없습니다. 서브플로우 카드에 이으세요.",
        "en": "A card on the main canvas cannot be connected to a card inside a subflow. Connect it to the subflow card.",
        "ja": "メインのカードとサブフロー内のカードは直接つなげません。サブフローカードにつないでください。",
    },
    "subflow_incomplete": {
        "ko": "서브플로우 카드와 그 시작 카드, 종료 카드는 따로 뺄 수 없습니다.",
        "en": "A subflow card and its start and end cards cannot be removed separately.",
        "ja": "サブフローカードとその開始カード、終了カードは個別に外せません。",
    },
    "subflow_canvas_required": {
        "ko": "서브플로우 안의 카드가 빠져 있어 저장하지 않았습니다. 화면을 새로 고친 뒤 다시 저장하세요.",
        "en": "Not saved: the cards inside a subflow are missing. Refresh the page and save again.",
        "ja": "サブフロー内のカードが抜けているため保存しませんでした。画面を更新してからもう一度保存してください。",
    },
    "subflow_card_started": {
        "ko": "이미 진행된 카드가 있어 서브플로우를 바꿀 수 없습니다.",
        "en": "The subflow cannot be changed because a card has already started.",
        "ja": "すでに進行したカードがあるため、サブフローを変更できません。",
    },
    "subflow_card_fixed": {
        "ko": "요구·버그 카드와 서브플로우의 시작·종료 카드는 옮길 수 없습니다.",
        "en": "A requirement or bug card and the start and end cards of a subflow cannot be moved.",
        "ja": "要求・バグカードとサブフローの開始・終了カードは移動できません。",
    },
    "subflow_card_not_discardable": {
        "ko": "서브플로우의 시작·종료 카드는 따로 폐기할 수 없습니다. 서브플로우 카드를 폐기하세요.",
        "en": "The start and end cards of a subflow cannot be discarded separately. Discard the subflow card.",
        "ja": "サブフローの開始・終了カードは個別に破棄できません。サブフローカードを破棄してください。",
    },
    "subflow_discarded": {
        "ko": "서브플로우가 폐기되어 있어 안쪽 카드만 바꿀 수 없습니다. 서브플로우 카드의 폐기를 먼저 취소하세요.",
        "en": "The subflow is discarded, so a card inside it cannot be changed alone. Undo the discard of the subflow "
              "card first.",
        "ja": "サブフローが破棄されているため、中のカードだけを変更できません。先にサブフローカードの破棄を取り消してください。",
    },
    "subflow_gate_git_not_allowed": {
        "ko": "서브플로우 안의 확인 카드는 통과와 반려만 합니다. 병합·커밋·push 설정은 켤 수 없습니다.",
        "en": "A confirm card inside a subflow only passes or rejects. Merge, commit and push cannot be turned on.",
        "ja": "サブフロー内の確認カードは通過と差し戻しだけを行います。マージ・コミット・push の設定はオンにできません。",
    },
    "subflow_merging": {
        "ko": "서브플로우의 종료 카드가 결과를 합치는 중이라 지금은 폐기할 수 없습니다.",
        "en": "The end card of the subflow is merging its results, so the subflow cannot be discarded now.",
        "ja": "サブフローの終了カードが結果をまとめているため、今は破棄できません。",
    },
    # Lines and placement rules.
    "graph_anchor_closed": {
        "ko": "이 카드는 다음 카드가 이미 실행돼서 붙일 수 없습니다. 붙일 수 있는 카드: {cards}",
        "en": "A card cannot be attached here because the next card has already started. Cards you can attach to: {cards}",
        "ja": "次のカードがすでに実行されたため、このカードには追加できません。追加できるカード: {cards}",
    },
    "graph_discarded_card_link": {
        "ko": "폐기된 카드에는 선을 이을 수 없습니다.",
        "en": "A discarded card cannot be connected.",
        "ja": "破棄されたカードには線をつなげません。",
    },
    "graph_join_card_required": {
        "ko": "여러 라인의 화살표는 합류 카드만 받을 수 있습니다. 합류 카드를 넣으세요.",
        "en": "Only a join card can take arrows from two or more lines. Put a join card in.",
        "ja": "複数のラインからの矢印は合流カードだけが受けられます。合流カードを入れてください。",
    },
    "graph_line_mainline_invalid": {
        "ko": "본래 라인을 이을 화살표는 그 카드에서 나가는 화살표 중에서 골라야 합니다.",
        "en": "Choose the arrow that continues the line among the arrows leaving that card.",
        "ja": "元のラインを続ける矢印は、そのカードから出る矢印の中から選んでください。",
    },
    "graph_line_mainline_started": {
        "ko": "이미 실행된 카드는 라인을 바꿀 수 없습니다. 라인이 바뀌는 카드: {cards}",
        "en": "A card that has already started cannot change its line. Cards whose line would change: {cards}",
        "ja": "すでに実行されたカードはラインを変更できません。ラインが変わるカード: {cards}",
    },
    "graph_lines_unavailable": {
        "ko": "라인 저장소가 아직 준비되지 않았습니다. 운영자에게 알리세요.",
        "en": "The line store is not ready yet. Tell an operator.",
        "ja": "ライン保存先がまだ準備されていません。運用者にお知らせください。",
    },
}


def server_ts() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def locale_of(request: Optional[Request]) -> str:
    value = (request.headers.get("x-locale") if request is not None else None) or "ko"
    return value if value in ("ko", "en", "ja") else "ko"


def message(code: str, request: Optional[Request]) -> str:
    table = RUN_EDIT_MESSAGES.get(code) or _MESSAGES.get(code) or _MESSAGES["internal_error"]
    return table[locale_of(request)]


def ok(body: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(status_code=status, content={"ok": True, "server_ts": server_ts(), **body})


def fail(request: Optional[Request], status: int, code: str, params: Optional[dict] = None,
         text: Optional[str] = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={
        "ok": False,
        "server_ts": server_ts(),
        "error": {"code": code, "message": text or message(code, request), "params": params or {}},
    })


def invalid(request: Request, errors: list[dict], message_key: str = "invalid_request") -> GraphApiError:
    return GraphApiError(422, "invalid_request", {"errors": errors}, message=message(message_key, request))


def authenticate(request: Request) -> str:
    """User access JWT only. Returns the user id."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        # verify_bearer answers 403 only for a valid worker token lacking read permission.
        if auth.status_code == 403:
            raise GraphApiError(403, "token_kind_not_allowed", {"token_kind": "worker"})
        raise GraphApiError(401, "unauthorized")
    if not auth.get("_is_user_jwt"):
        raise GraphApiError(403, "token_kind_not_allowed", {"token_kind": "worker"})
    user_id = auth.get("issued_to") or auth.get("sub")
    if not user_id:
        raise GraphApiError(401, "unauthorized")
    # the origin this person reached the server on, for their request-less AI starts
    # (a remote Agent must not be handed loopback; ``operator_base``). Never refuses the request.
    from flowgate.account.settings.system import operator_base  # noqa: PLC0415
    operator_base.remember(str(user_id), request)
    return str(user_id)


def authorize(user_id: str, group: dict, required: str) -> None:
    permission = READ_PERMISSION if required == "read" else WRITE_PERMISSION
    if not has_permission(user_id, group.get("project_id") or "", permission):
        raise GraphApiError(403, "flow_access_denied", {"flow_id": group["group_id"], "required": required})


def authorize_project(user_id: str, project_id: str, required: str) -> None:
    """The same permissions as ``authorize``, for a project-wide request (no single Flow)."""
    permission = READ_PERMISSION if required == "read" else WRITE_PERMISSION
    if not has_permission(user_id, project_id or "", permission):
        raise GraphApiError(403, "project_access_denied", {"project_id": project_id, "required": required})


def client_id_of(request: Request) -> Optional[str]:
    raw = request.headers.get("x-canvas-client-id")
    if raw is None:
        return None
    if not CLIENT_ID_RE.match(raw):
        raise invalid(request, [{"field": "header.x-canvas-client-id", "reason": "invalid_format"}])
    return raw


# a handler whose answer status depends on the outcome (a gate decision: 200 done / 202
# accepted) names it under this key of its body; the key itself is never sent.
STATUS_KEY = "__http_status__"


def run(request: Request, handler: Callable[[], dict], status: int = 200) -> JSONResponse:
    """Call the handler and map every outcome onto the the plan envelope."""
    try:
        body = handler()
        if isinstance(body, dict) and STATUS_KEY in body:
            body = dict(body)
            status = int(body.pop(STATUS_KEY))
        return ok(body, status)
    except GraphApiError as exc:
        params, text = exc.params, exc.message or (message(exc.message_key, request) if exc.message_key else None)
        if exc.code == "graph_anchor_closed":
            # The Canvas shows the cards a new card may follow (their card numbers, e.g. #3, #6).
            refs = ", ".join(c.get("ref") or "" for c in params.get("attachable_cards") or []) or "-"
            text = message(exc.code, request).format(cards=refs)
        elif exc.code == "graph_line_mainline_started":
            refs = ", ".join(c.get("ref") or "" for c in params.get("cards") or []) or "-"
            text = message(exc.code, request).format(cards=refs)
        elif exc.code in ("graph_discarded_card_link", "graph_join_card_required", "graph_line_mainline_invalid",
                          "graph_lines_unavailable"):
            text = message(exc.code, request)
        if exc.code == "graph_validation_failed":
            params = {**params, "issues": fill_issue_messages(params.get("issues") or [], locale_of(request))}
            text = text or message(exc.code, request).format(count=len(params["issues"]))
        return fail(request, exc.status, exc.code, params, text)
    except (FlowLockTimeout, Exception) as exc:  # noqa: BLE001 — the earlier implementation E-02/E-03: rolled back, 500
        trace_id = f"gw_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(2)}"
        _log.exception("graph api failure trace_id=%s: %s", trace_id, exc)
        return fail(request, 500, "internal_error", {"trace_id": trace_id})
