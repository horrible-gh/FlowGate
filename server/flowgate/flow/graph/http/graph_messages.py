"""Display messages of validation issues in ko / en / ja.

Clients branch on ``code`` / ``structure`` only; ``message`` is for display and may change.
Keys the domain attaches for wording (``_`` prefix) are used here and never sent.
"""
from __future__ import annotations

SOURCE_MESSAGES = {
    "flow_archived": {
        "ko": "보관된 플로우입니다. 변경하려면 먼저 복원하세요.",
        "en": "This Flow is archived. Restore it before making changes.",
        "ja": "保管されたフローです。変更するには先に復元してください。",
    },
    "graph_git_required": {
        "ko": "문서 전용 Graph attempt의 소스 작업에는 Git 통합이 필요합니다.",
        "en": "Source access for a document-only Graph attempt requires Git integration.",
        "ja": "文書専用 Graph attempt のソース操作には Git 統合が必要です。",
    },
    "graph_worktree_unavailable": {
        "ko": "Graph attempt의 전용 작업 공간을 확인할 수 없습니다.",
        "en": "The dedicated Graph attempt worktree is unavailable.",
        "ja": "Graph attempt 専用のワークツリーを確認できません。",
    },
    "graph_attempt_source_unsupported": {
        "ko": "이 소스 경로는 Graph attempt를 지원하지 않습니다.",
        "en": "This source operation does not support Graph attempts.",
        "ja": "このソース操作は Graph attempt に対応していません。",
    },
    # a late write / result of a stopping run or an attempt / execution that no longer owns it
    "graph_attempt_inactive": {
        "ko": "이 Graph attempt는 더 이상 쓰기·결과 반영을 받을 수 없습니다(실행 정지 중이거나 attempt가 무효화됨).",
        "en": "This Graph attempt no longer accepts writes or results (the run is stopping or the attempt was invalidated).",
        "ja": "この Graph attempt はもう書き込み・結果反映を受け付けません（実行の停止中、または attempt が無効化されました）。",
    },
}

RUN_EDIT_MESSAGES = {
    "graph_time_machine_blocked": {
        "ko": "Graph Time Machine을 안전하게 실행할 수 없습니다. 차단 사유를 확인하세요.",
        "en": "Graph Time Machine cannot run safely. Check the blocking reasons.",
        "ja": "Graph Time Machine を安全に実行できません。ブロック理由を確認してください。",
    },
    # an unfinished Graph Time Machine operation refuses commands / edits; a partial failure
    "graph_time_machine_in_progress": {
        "ko": "Graph Time Machine 작업이 끝나지 않았습니다. 완료 또는 복구 뒤에 다시 시도하세요.",
        "en": "A Graph Time Machine operation is unfinished. Try again once it is finished or recovered.",
        "ja": "Graph Time Machine の操作が完了していません。完了または復旧の後に再試行してください。",
    },
    "graph_time_machine_partial_failed": {
        "ko": "Graph Time Machine의 Git 되돌리기 뒤 상태 반영에 실패했습니다. 서버 재시작 시 복구되며 그 전에는 실행할 수 없습니다.",
        "en": "Graph Time Machine reverted Git but could not update the run state. It is recovered at the server "
              "restart; until then the flow cannot run.",
        "ja": "Graph Time Machine は Git を戻しましたが状態の反映に失敗しました。サーバー再起動時に復旧され、それまでは実行できません。",
    },
    "graph_engine_owned": {
        "ko": "이 Flow는 Graph 엔진이 담당합니다. Graph Time Machine을 사용하세요.",
        "en": "This flow is owned by the Graph engine. Use Graph Time Machine.",
        "ja": "このフローは Graph エンジンの担当です。Graph Time Machine を使用してください。",
    },
    "graph_run_locked": {
        "ko": "실행 중·일시정지·정지 중인 Flow는 편집할 수 없습니다.",
        "en": "A running, paused or stopping flow cannot be edited.",
        "ja": "実行中・一時停止中・停止中のフローは編集できません。",
    },
    "graph_node_protected": {
        "ko": "완료·개방·리뷰 노드와 그 입력선은 변경할 수 없습니다.",
        "en": "Done, open and review nodes and their incoming edges cannot be changed.",
        "ja": "完了・開放・レビューノードとその入力エッジは変更できません。",
    },
    "graph_node_key_reused": {
        "ko": "삭제한 노드의 키를 다시 사용할 수 없습니다.",
        "en": "A deleted node key cannot be reused.",
        "ja": "削除したノードのキーは再利用できません。",
    },
    # also refused while a confirm card is unresolved (``reason`` gate_rejected /
    # gate_recovery_reset_required in the params)
    "graph_revision_migration_blocked": {
        "ko": "진행 중 attempt나 해결되지 않은 확인 카드(반려·회차 분리 대기)가 있어 최신 개정으로 이관할 수 없습니다. "
              "표시된 카드보다 앞에 있는 완료된 카드에서 Time Machine으로 그 카드부터 표시된 카드까지 되돌린 뒤"
              "(거절된 확인 카드는 그 카드에서) 다시 시도하세요.",
        "en": "The run cannot adopt the latest revision while an attempt is active or a confirm card is unresolved "
              "(rejected, or waiting for its round split). Use Time Machine on a completed card before the listed cards "
              "(for a rejected confirm card, on that card) to rewind from it through the listed cards, then try again.",
        "ja": "進行中の attempt または未解決の確認カード（差し戻し・回次分離待ち）があるため最新リビジョンへ移行できません。"
              "表示されたカードより前にある完了済みカードで Time Machine により、そのカードから表示されたカードまで"
              "巻き戻してから（却下された確認カードはそのカードで）再度お試しください。",
    },
    # a confirm gate's settings are locked outside the pending / open gate of a running or idle
    # run (a reserved decision, a finished gate, a pause, a Time Machine, a conflict, a pending round split)
    "gate_settings_locked": {
        "ko": "지금은 이 확인 카드의 설정을 바꿀 수 없습니다.",
        "en": "The settings of this confirm card cannot be changed now.",
        "ja": "現在、この確認カードの設定は変更できません。",
    },
    # the screen the request was made from is out of date (settings version / attempt / decision)
    "gate_context_changed": {
        "ko": "화면의 내용이 최신이 아닙니다. 다시 불러온 뒤 시도하세요.",
        "en": "The screen is out of date. Reload and try again.",
        "ja": "画面の内容が最新ではありません。再読み込みしてからやり直してください。",
    },
    # the gate decision intake
    "gate_request_conflict": {
        "ko": "같은 요청 ID로 다른 내용의 결정이 이미 접수되었습니다.",
        "en": "A decision with different content was already received under the same request ID.",
        "ja": "同じリクエスト ID で内容の異なる決定がすでに受け付けられています。",
    },
    "gate_decision_in_progress": {
        "ko": "이 확인 카드의 이전 결정이 아직 처리 중입니다.",
        "en": "An earlier decision on this confirm card is still being processed.",
        "ja": "この確認カードの以前の決定がまだ処理中です。",
    },
    # (T-3): a confirm card has no rejection any more (the Time Machine and a memo stand in for it)
    "gate_reject_removed": {
        "ko": "확인 카드는 반려할 수 없습니다. 확인(✓)만 할 수 있습니다.",
        "en": "A confirm card cannot be rejected any more. It can only be confirmed (✓).",
        "ja": "確認カードは差し戻しできません。確認（✓）のみ可能です。",
    },
    "gate_git_unavailable": {
        "ko": "이 그룹의 Git 작업 공간을 사용할 수 없어 Git 반영이나 아카이브가 필요한 확인을 접수할 수 없습니다.",
        "en": "The group's Git workspace is not available, so a confirm that needs a Git apply or an archive cannot be "
              "accepted.",
        "ja": "このグループの Git 作業領域を使用できないため、Git 反映やアーカイブが必要な確認を受け付けられません。",
    },
    "gate_settings_invalid": {
        "ko": "확인 카드의 Git 반영 설정을 이 조합으로 실행할 수 없습니다. 설정을 고친 뒤 다시 확인하세요.",
        "en": "The confirm card's Git settings cannot run as they are. Fix the settings and confirm again.",
        "ja": "確認カードの Git 反映設定はこの組み合わせでは実行できません。設定を直してから再度確認してください。",
    },
    "gate_decision_blocked": {
        "ko": "진행 중인 다른 반영 작업이 있어 지금은 결정할 수 없습니다.",
        "en": "Another apply operation is in progress, so no decision can be made now.",
        "ja": "進行中の他の反映作業があるため、現在は決定できません。",
    },
    "gate_node_not_found": {
        "ko": "이 실행에 해당 확인 카드가 없습니다.",
        "en": "The run has no such confirm card.",
        "ja": "この実行に該当する確認カードがありません。",
    },
    # (retry / cancel / resolve of an accepted decision)
    "gate_decision_not_found": {
        "ko": "이 확인 카드에 해당 결정이 없습니다.",
        "en": "The confirm card has no such decision.",
        "ja": "この確認カードに該当する決定がありません。",
    },
    "gate_decision_not_retryable": {
        "ko": "이 결정은 다시 시도할 수 없습니다.",
        "en": "This decision cannot be retried.",
        "ja": "この決定は再試行できません。",
    },
    "gate_decision_not_cancelable": {
        "ko": "이 결정은 지금 취소할 수 없습니다.",
        "en": "This decision cannot be canceled now.",
        "ja": "この決定は現在取り消せません。",
    },
    "gate_effects_present": {
        "ko": "이미 반영된 Git 효과가 있어 취소할 수 없습니다. 다시 시도하거나 해결 처리로 종결하세요.",
        "en": "Git effects already took place, so it cannot be canceled. Retry it or close it through recovery.",
        "ja": "すでに反映された Git の効果があるため取り消せません。再試行するか、解決処理で終結してください。",
    },
    "gate_effects_unknown": {
        "ko": "Git 효과가 있었는지 확인할 수 없어 취소할 수 없습니다. 다시 시도하거나 해결 처리로 종결하세요.",
        "en": "Whether Git effects took place is unknown, so it cannot be canceled. Retry it or close it through "
              "recovery.",
        "ja": "Git の効果の有無を確認できないため取り消せません。再試行するか、解決処理で終結してください。",
    },
    "gate_job_active": {
        "ko": "이 결정의 Git 작업이 실행 중입니다. 작업이 멈춘 뒤 다시 요청하세요.",
        "en": "The decision's Git job is running. Request again once it has stopped.",
        "ja": "この決定の Git 作業が実行中です。作業が止まってから再度リクエストしてください。",
    },
    "gate_resolution_not_allowed": {
        "ko": "복구가 필요한 결정만 해결 처리로 종결할 수 있습니다.",
        "en": "Only a decision that needs recovery can be closed through recovery.",
        "ja": "復旧が必要な決定のみ解決処理で終結できます。",
    },
    "gate_effects_unverified": {
        "ko": "필요한 Git 효과의 성공을 확인할 수 없어 효과 확정으로 종결할 수 없습니다.",
        "en": "The required Git effects cannot be verified, so it cannot be closed as effects confirmed.",
        "ja": "必要な Git の効果の成功を確認できないため、効果確定で終結できません。",
    },
    # Hold cannot be set on a node done in the Flow's run
    "graph_hold_done_node": {
        "ko": "완료된 노드에는 Hold를 설정할 수 없습니다.",
        "en": "Hold cannot be set on a done node.",
        "ja": "完了したノードには Hold を設定できません。",
    },
}

# The wake-up call of a card run's chat (card_followup) asking for edit / edit-once source access while the Flow's
# Graph run is running, paused or stopping -- refused with the lock code ``graph_run_locked`` and this wording, then
# retried. Every other chat call is taken as a read call instead and never sees it.
CHAT_SOURCE_LOCKED = {
    "ko": "이 Flow의 Graph 실행이 진행 중(실행·일시정지·정지 중)이라 채팅으로 소스를 수정할 수 없습니다. 읽기 모드로 사용하세요.",
    "en": "This flow's Graph run is running, paused or stopping, so a chat cannot change the source. Use the read mode.",
    "ja": "このフローの Graph 実行が進行中（実行中・一時停止中・停止中）のため、チャットでソースを変更できません。読み取りモードを使用してください。",
}

# stable reason codes; message text is display-only.
TIME_MACHINE_REASONS = {
    "run_missing": (
        "되돌릴 Graph 실행이 없습니다.", "There is no Graph run to rewind.", "巻き戻す Graph 実行がありません。"),
    "run_not_idle": (
        "실행이 idle 상태가 아닙니다.", "The run is not idle.", "実行が idle 状態ではありません。"),
    "executions_in_progress": (
        "요청 또는 실행 중인 AI 실행이 있습니다.", "AI executions are requested or running.",
        "要求中または実行中の AI 実行があります。"),
    "integrations_in_progress": (
        "대기 또는 진행 중인 결과 통합이 있습니다.", "Result integrations are pending or in progress.",
        "待機中または進行中の結果統合があります。"),
    "merge_conflict_open": (
        "Graph attempt 병합 충돌 세션이 열려 있습니다.", "A Graph attempt merge conflict session is open.",
        "Graph attempt のマージ競合セッションが開いています。"),
    "integration_head_input": (
        "통합 결과를 입력으로 사용한 카드의 입력 기록이 불완전합니다.",
        "A card that consumed the integrated result has incomplete input history.",
        "統合結果を入力に使ったカードの入力履歴が不完全です。"),
    "commit_attribution_missing": (
        "대상의 커밋 귀속 기록이 없습니다.", "Commit attribution is missing for a target.",
        "対象のコミット帰属記録がありません。"),
    "gate_jobs_in_progress": (
        "미완료 gate 작업이 있습니다.", "Gate jobs are unfinished.", "未完了の gate ジョブがあります。"),
    "node_not_done": (
        "지정 노드가 완료 상태가 아닙니다.", "The selected node is not done.", "指定ノードは完了していません。"),
    "node_outside_run_scope": (
        "지정 노드가 실행 대상 밖입니다.", "The selected node is outside the run scope.",
        "指定ノードは実行対象外です。"),
    "previous_operation_incomplete": (
        "이전 Graph Time Machine 작업의 완료 또는 복구가 필요합니다.",
        "A previous Graph Time Machine operation must finish or be recovered.",
        "以前の Graph Time Machine 操作の完了または復旧が必要です。"),
    "execution_history_incomplete": (
        "실행 개정 또는 입력 의존 기록이 불완전합니다.", "Execution revision or input dependency history is incomplete.",
        "実行リビジョンまたは入力依存の記録が不完全です。"),
    # judged by the operation itself (its plan, its Git step)
    "integration_commit_shared": (
        "대상의 병합 커밋을 대상 밖 attempt도 가리킵니다.", "A target's merge commit is shared with an attempt outside the targets.",
        "対象のマージコミットを対象外の attempt も指しています。"),
    "git_revert_blocked": (
        "병합 커밋을 안전하게 되돌릴 수 없어 그룹 브랜치를 원래 상태로 두었습니다.",
        "A merge commit could not be reverted safely; the group branch was left as it was.",
        "マージコミットを安全に戻せないため、グループブランチを元の状態のままにしました。"),
    # the restore from the cards' reflections
    "reflection_unrecorded": (
        "되돌릴 커밋의 반영결과가 기록되지 않아 되돌리지 않았습니다. 그룹 브랜치는 그대로입니다.",
        "A commit to undo has no recorded reflection, so nothing was reverted. The group branch is unchanged.",
        "戻すコミットの反映結果が記録されていないため、戻しませんでした。グループブランチはそのままです。"),
    "reflection_unavailable": (
        "반영결과를 확인할 수 없어 되돌리지 않았습니다. 그룹 브랜치는 그대로입니다.",
        "The reflections could not be checked, so nothing was reverted. The group branch is unchanged.",
        "反映結果を確認できないため、戻しませんでした。グループブランチはそのままです。"),
    "staged_changes": (
        "작업 폴더에 스테이징된 변경이 있어 되돌리지 않았습니다. 스테이징을 풀고 다시 시도하세요.",
        "The worktree has staged changes, so nothing was reverted. Unstage them and try again.",
        "作業フォルダーにステージ済みの変更があるため、戻しませんでした。ステージを解除して再試行してください。"),
    "no_worktree": (
        "이 Flow의 작업 폴더가 없어 되돌리지 않았습니다. 그룹 브랜치는 그대로입니다.",
        "This Flow has no worktree, so nothing was reverted. The group branch is unchanged.",
        "この Flow の作業フォルダーがないため、戻しませんでした。グループブランチはそのままです。"),
    # before a rewind that moves branches starts (a join, a card of another line)
    "already_published": (
        "이미 병합되었거나 푸시된 합류가 있어 되돌릴 수 없습니다.",
        "A join to undo is merged or pushed already, so it cannot be rewound.",
        "すでにマージまたはプッシュされた合流があるため、巻き戻せません。"),
    "chat_ai_active": (
        "이 Flow에서 채팅 AI가 작업 중입니다.", "A chat AI is working in this Flow.",
        "この Flow でチャット AI が作業中です。"),
    "worktree_dirty": (
        "되돌릴 브랜치의 작업 폴더에 커밋하지 않은 변경이 있습니다.",
        "A worktree of a branch to rewind has uncommitted changes.",
        "巻き戻すブランチの作業フォルダーにコミットしていない変更があります。"),
    "gate_decision_reserved": (
        "확인 카드의 결정이 아직 처리 중입니다.", "A gate decision is still being carried out.",
        "確認カードの決定がまだ処理中です。"),
    "checks_in_progress": (
        "대기 또는 실행 중인 Self-check, 테스트, 명령이 있습니다.",
        "Self-checks, tests or commands are waiting or running.",
        "待機中または実行中の Self-check、テスト、コマンドがあります。"),
    "git_jobs_in_progress": (
        "아직 끝나지 않은 Git 작업이 있습니다.", "Git jobs of this Flow are unfinished.",
        "まだ終わっていない Git ジョブがあります。"),
    "approval_in_progress": (
        "문서 승인이 진행 중이거나 복구가 필요합니다.", "A document approval is in progress or needs recovery.",
        "文書の承認が進行中か、復旧が必要です。"),
    "attempt_workspace_open": (
        "되돌릴 구간에서 시작한 다른 카드의 작업 폴더가 열려 있습니다.",
        "Another card is open in a workspace that starts from the commits to rewind.",
        "巻き戻す区間から始まった別のカードの作業フォルダーが開いています。"),
    "work_slot_released": (
        "확인 카드의 정리로 작업 폴더가 반납되어 되돌릴 수 없습니다.",
        "The worktree was released by a gate's cleanup, so nothing can be rewound.",
        "確認カードの整理で作業フォルダーが返却されたため、巻き戻せません。"),
    "workspace_job_failed": (
        "되돌릴 구간에서 시작하는 작업 폴더의 준비가 실패한 상태입니다.",
        "Preparing a worktree that starts from the commits to rewind has failed.",
        "巻き戻す区間から始まる作業フォルダーの準備が失敗しています。"),
    "work_base_unsettled": (
        "이 Flow의 작업 기준이 확정되지 않았습니다.", "The work base of this Flow is not settled.",
        "この Flow の作業基準が確定していません。"),
    "commits_unverified": (
        "되돌릴 커밋을 브랜치에서 확인할 수 없어 되돌리지 않았습니다.",
        "The commits to undo could not be verified on their branch, so nothing was changed.",
        "戻すコミットをブランチで確認できないため、戻しませんでした。"),
    "line_tip_missing": (
        "지워진 라인 브랜치의 마지막 커밋을 찾을 수 없어 되돌리지 않았습니다.",
        "The last commit of a deleted line branch could not be found, so nothing was changed.",
        "削除されたラインブランチの最後のコミットが見つからないため、戻しませんでした。"),
}


def time_machine_reasons(reasons: list[dict], locale: str) -> list[dict]:
    index = ("ko", "en", "ja").index(locale) if locale in ("ko", "en", "ja") else 0
    return [{**r, "message": TIME_MACHINE_REASONS[r["code"]][index]} for r in reasons]


_RULE = {
    "multiple_start": ("시작 노드가 여러 개인 그래프", "a graph with several start nodes", "開始ノードが複数あるグラフ"),
    "branch": ("분기(나가는 엣지 여러 개)", "a branch (several outgoing edges)", "分岐（出ていくエッジが複数）"),
    "edge_condition": ("엣지 조건", "an edge condition", "エッジ条件"),
    "join": ("합류(들어오는 엣지 여러 개)", "a join (several incoming edges)", "合流（入ってくるエッジが複数）"),
    "report_pair": ("보고 문서 노드(지시-보고 쌍)", "a report document node (instruction-report pair)",
                    "報告文書ノード（指示-報告ペア）"),
    "cycle": ("순환(되돌아가는 엣지)", "a cycle (an edge going back)", "循環（戻るエッジ）"),
}
_MEANING = {
    "gate_node": ("confirm 카드", "the confirm card", "confirm カード"),
    "custom_node": ("사용자 정의 카드", "a user-defined card", "ユーザー定義カード"),
}
_ROOT_PREFIX = (
    "root 문서를 결합할 시작 노드를 정할 수 없습니다: ",
    "Cannot decide the start node to bind the root document to: ",
    "ルート文書を結合する開始ノードを決められません: ",
)
_FIXED = {
    "empty_graph": ("노드가 하나도 없습니다.", "The graph has no node.", "ノードが一つもありません。"),
    "dangling_edge": ("끝점 노드가 없는 엣지입니다.", "An edge points at a node that does not exist.",
                      "端点ノードがないエッジです。"),
    "duplicate_edge": ("같은 두 노드를 잇는 엣지가 둘 이상입니다.", "Two or more edges connect the same two nodes.",
                       "同じ二つのノードを結ぶエッジが複数あります。"),
    "unreachable_node": ("시작 노드에서 도달할 수 없는 노드입니다.", "The node cannot be reached from a start node.",
                         "開始ノードから到達できないノードです。"),
    # pre-run validation (``flowgate.flow.graph.validation``, the discussion rules 3 / 4)
    "excluded_path_join": (
        "실행 대상이 아닌 경로가 실행 경로에 합류합니다. 요구사항·버그 노드에서 시작하지 않는 경로는 실행 경로에 연결할 수 없습니다.",
        "A path that is not run (it does not start from a requirement / bug node) joins the run path.",
        "実行対象ではない経路（要求・バグノードから始まらない経路）が実行経路に合流しています。",
    ),
    "cycle": ("순환 연결은 허용하지 않습니다.", "A cycle (an edge going back) is not allowed.",
              "循環（戻るエッジ）は許可されません。"),
    "non_palette_doc_type": (
        "Palette 기본 문서 타입이 아닌 노드를 허용할지 아직 정해지지 않았습니다.",
        "Whether a node of a non-Palette document type is allowed has not been decided yet.",
        "Palette の基本文書タイプ以外のノードを許可するかはまだ決まっていません。",
    ),
    "root_binding_start_removed": (
        "결합된 시작 노드를 지운 초안은 확정할 수 없습니다.",
        "A draft that removed the bound start node cannot be confirmed.",
        "結合された開始ノードを削除した下書きは確定できません。",
    ),
    "root_binding_condition_changed": (
        "결합된 시작 노드의 조건(시작 노드·문서 타입)이 바뀌었습니다.",
        "The bound start node no longer meets its condition (start node, document type).",
        "結合された開始ノードの条件（開始ノード・文書タイプ）が変わりました。",
    ),
}
_LOCALES = ("ko", "en", "ja")


def _pick(texts: tuple, locale: str) -> str:
    return texts[_LOCALES.index(locale) if locale in _LOCALES else 0]


def issue_message(issue: dict, locale: str) -> str:
    code, structure = issue.get("code"), issue.get("structure")
    if code == "rule_undecided" and structure in _RULE:
        subject = _pick(_RULE[structure], locale)
        return _pick((f"{subject}의 실행 규칙이 아직 정해지지 않았습니다.",
                      f"The execution rule for {subject} has not been decided yet.",
                      f"{subject}の実行ルールはまだ決まっていません。"), locale)
    if code == "rule_undecided" and structure in _MEANING:
        subject = _pick(_MEANING[structure], locale)
        return _pick((f"{subject}의 실행 의미가 아직 정해지지 않았습니다.",
                      f"The execution meaning of {subject} has not been decided yet.",
                      f"{subject}の実行上の意味はまだ決まっていません。"), locale)
    if code == "rule_undecided" and structure == "non_palette_doc_type":
        return _pick(_FIXED["non_palette_doc_type"], locale)
    if code == "root_binding_start_removed":
        return _pick(_FIXED["root_binding_condition_changed" if issue.get("_condition_changed") else code], locale)
    doc_type = issue.get("_root_doc_type") or "R/B"
    if code == "root_binding_ambiguous_root":
        n = issue.get("_root_count") or len(issue.get("node_keys") or [])
        return _pick(_ROOT_PREFIX, locale) + _pick((f"요구 문서(R/B)가 {n}건입니다.", f"there are {n} R/B documents.",
                                                    f"要求文書（R/B）が {n} 件あります。"), locale)
    if code == "root_binding_no_start_node":
        return _pick(_ROOT_PREFIX, locale) + _pick((f"문서 타입이 {doc_type}인 시작 노드가 없습니다.",
                                                    f"no start node has document type {doc_type}.",
                                                    f"文書タイプ {doc_type} の開始ノードがありません。"), locale)
    if code == "root_binding_ambiguous_start":
        return _pick(_ROOT_PREFIX, locale) + _pick((f"문서 타입이 {doc_type}인 시작 노드가 둘 이상입니다.",
                                                    f"several start nodes have document type {doc_type}.",
                                                    f"文書タイプ {doc_type} の開始ノードが複数あります。"), locale)
    return _pick(_FIXED.get(code, (code or "", code or "", code or "")), locale)


def fill_issue_messages(issues: list[dict], locale: str) -> list[dict]:
    """Copies of ``issues`` with ``message`` set and the internal ``_`` keys removed."""
    out = []
    for item in issues:
        public = {k: v for k, v in item.items() if not k.startswith("_")}
        public["message"] = issue_message(item, locale)
        out.append(public)
    return out
