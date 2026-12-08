"""Authoring guides of the worker mentions: the test specification (TS) grammar, the host shell guidance and the
instruction authoring (N/T/T2) section.

Moved out of ``service`` unchanged; ``service`` still exports every name defined here.
"""
from __future__ import annotations

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.delivery.verify.runs import command as test_command_service
from flowgate.ai.prompt.mention.section_helpers import _section


# TS is authored by the worker (excluded from auto-instruction), and FlowGate runs
# it remotely from the project source root. Without this block the worker receives a
# generic new-document mention and the TS it writes fails parse_test_plan
# (no_test_cases / invalid_case_block). The three H2 headers and the Korean field labels
# fields are matched verbatim by test_run_service.parse_test_plan; the earlier implementation added the
# English aliases (Setup/Test Cases/Teardown, expect|expected/start/wait) as a second
# accepted spelling, not a replacement — either form parses. This guide was still
# English-fixed regardless of the worker's requested locale (follow-up); it
# now follows the same convention the earlier implementation set for the TR grammar: the ko request shows
# the Korean form as the primary example, en/ja requests show the English form as the
# primary example (there is no ja grammar alias — the earlier implementation/0355), and both note the other
# spelling still parses. 'cmd' and the section/field GRAMMAR TOKENS themselves are
# never translated — only the surrounding prose is.
_TS_AUTHORING_TYPES = {"TS"}

# the default grammar for a NEW TS is the test specification (contract 2).
# It is prepended to the legacy executable grammar below, which stays verbatim as the rule
# for revising an existing unmarked TS (legacy TS keep their meaning).
_TS_SPEC_AUTHORING_TEXT = {
    "ko": (
        '새 TS는 사람이 검토·승인하는 시험사양서(test specification)로 작성하십시오. frontmatter에\n'
        '`test_contract_version: 2` 를 반드시 넣으십시오 — 이 표시가 있는 TS는 FlowGate가 셸 명령으로\n'
        '실행하지 않고, 시험 결과를 Case ID별로 받아 시험성적서(TSR)를 조립합니다. 표시가 없는 TS는\n'
        '기존 실행형(legacy) TS로 계속 취급됩니다.\n'
        '\n'
        '---\n'
        'test_contract_version: 2\n'
        '---\n'
        '# <시험사양서 제목>\n'
        '\n'
        '<선택: 범위·전제 설명>\n'
        '\n'
        '## 시험 사양\n'
        '\n'
        '### TC-001: <케이스 제목>\n'
        '- category: normal | negative | boundary | regression\n'
        '- requirement: <R/설계/AC 참조; 예: R0001 §4.2 / AC-03>\n'
        '- execution_mode: automated | ai | manual | external\n'
        '- required: true | false\n'
        '- precondition: <전제조건>\n'
        '- input: <입력/조건>\n'
        '- procedure: <시험 절차; 여러 줄이면 다음 줄부터 두 칸 들여쓰기>\n'
        '- expected: <기대 결과 — 요구사항에서 온 값>\n'
        '- check_points: <확인 관점>\n'
        '- run_command: <automated 필수: 테스트를 실행하는 명령; 예: node --test tests/login.test.mjs / npm test / go test ./...>\n'
        '\n'
        'automated 케이스는 제출 전에 실제 assertion이 있는 테스트 코드를 소스 도구로 작성하거나 기존 테스트를 확인하십시오. 언어와 테스트 프레임워크는 프로젝트에 맞춥니다.\n'
        'run_command에는 실행 파일 하나와 인수만 적고, 저장소 루트 기준으로 실행됩니다.\n'
        '셸, 파이프·리다이렉션, 인라인 코드, git·네트워크·삭제 도구는 거부됩니다. {junit}은 JUnit XML 보고서 경로로 바뀝니다. 종료 코드 0이 PASS입니다.\n'
        '숫자, 설명, 존재하지 않는 파일을 실행 명령으로 쓰지 마십시오. 코드를 작성하지 못하면 완료로 보고하지 마십시오.\n'
        '규칙: Case ID는 TS 안에서 유일해야 합니다. 모든 Case가 required: false여도 됩니다.\n'
        'required를 생략하면 필수(true)로 봅니다. execution_mode는 automated=서버가 run_command를\n'
        '실행, ai=AI 작업자가 직접 확인해 결과를 기록, manual=사람이 확인, external=외부에서 기록입니다.\n'
        '필드 이름(category, requirement, …)은 번역하지 않는 문법 토큰입니다. cmd/assert/setup 같은\n'
        '실행형 필드는 시험사양서에서 거부됩니다. 기대 결과는 구현을 보고 쓰지 말고 R/승인 설계/AC/\n'
        '지시를 근거로 쓰십시오. 케이스 수보다 요구사항·AC 커버리지(정상/부정/경계/회귀)를 우선하십시오.\n'
        '자동 시험 코드는 저장소 테스트로 두고, JUnit 결과에서 `flowgate.case_id` 속성이나 테스트 이름의\n'
        '`TC_001` 토큰으로 Case ID를 연결할 수 있습니다. 서버는 필수 Case 기준으로 종합 판정을 직접\n'
        '계산하므로 문서나 결과에 적은 종합 PASS는 판정에 쓰이지 않습니다.\n'
        '\n'
        '── 기존 실행형 TS(test_contract_version 표시 없음)를 고칠 때만 아래 문법을 씁니다 ──\n'
        '\n'
        ''
    ),
    "ja": (
        '新しいTSは、人がレビュー・承認する試験仕様書(test specification)として作成してください。\n'
        'frontmatterに `test_contract_version: 2` を必ず入れてください — この表示のあるTSはFlowGateが\n'
        'シェルコマンドとして実行せず、Case ID別の試験結果を受け取って試験成績書(TSR)を組み立てます。\n'
        '表示のないTSは従来の実行型(legacy)TSとして扱われます。\n'
        '\n'
        '---\n'
        'test_contract_version: 2\n'
        '---\n'
        '# <試験仕様書タイトル>\n'
        '\n'
        '## Test Specification\n'
        '\n'
        '### TC-001: <ケースタイトル>\n'
        '- category: normal | negative | boundary | regression\n'
        '- requirement: <R/設計/AC参照>\n'
        '- execution_mode: automated | ai | manual | external\n'
        '- required: true | false\n'
        '- precondition: <前提条件>\n'
        '- input: <入力/条件>\n'
        '- procedure: <試験手順; 複数行は次の行から2スペース字下げ>\n'
        '- expected: <期待結果 — 要件から来る値>\n'
        '- check_points: <確認観点>\n'
        '- run_command: <automatedでは必須: テストを実行するコマンド; 例: node --test tests/login.test.mjs / npm test / go test ./...>\n'
        '\n'
        'automatedケースは提出前に、実際のassertionを持つテストコードをソースツールで作成するか既存テストを確認してください。言語とテストフレームワークはプロジェクトに合わせます。\n'
        'run_commandには実行ファイル1つと引数だけを書き、リポジトリのルートで実行されます。\n'
        'シェル、パイプ・リダイレクト、インラインコード、git・ネットワーク・削除ツールは拒否されます。{junit}はJUnit XMLレポートのパスに置き換わります。終了コード0がPASSです。\n'
        '数値、説明、存在しないファイルを実行コマンドにしないでください。コードを作成できなければ完了と報告しないでください。\n'
        '規則: Case IDはTS内で一意です。全Caseをrequired: falseにできます。requiredを省略すると\n'
        '必須(true)とみなします。execution_modeは automated=サーバーがrun_commandを実行、\n'
        'ai=AI作業者が自ら確認して結果を記録、manual=人が確認、external=外部で記録です。フィールド名は\n'
        '翻訳しない文法トークンです。cmd/assert/setupなどの実行型フィールドは試験仕様書では拒否されます。\n'
        '期待結果は実装を見て書かず、R/承認済み設計/AC/指示を根拠にしてください。ケース数より\n'
        '要件・ACのカバレッジ(正常/異常/境界/回帰)を優先してください。JUnit結果では `flowgate.case_id`\n'
        'プロパティまたはテスト名の `TC_001` トークンでCase IDを連結できます。総合判定はサーバーが必須\n'
        'Caseから計算するため、文書や結果に書いた総合PASSは判定に使われません。\n'
        '\n'
        '── 既存の実行型TS(test_contract_version表示なし)を修正する場合のみ、以下の文法を使います ──\n'
        '\n'
        ''
    ),
    "en": (
        'Write a new TS as a test SPECIFICATION that a human reviews and approves. Put\n'
        '`test_contract_version: 2` in its frontmatter — FlowGate never executes such a TS as shell\n'
        'commands; it collects results per Case ID and assembles the test report (TSR). A TS without\n'
        'the marker keeps being a legacy executable TS.\n'
        '\n'
        '---\n'
        'test_contract_version: 2\n'
        '---\n'
        '# <specification title>\n'
        '\n'
        '## Test Specification\n'
        '\n'
        '### TC-001: <case title>\n'
        '- category: normal | negative | boundary | regression\n'
        '- requirement: <R/design/AC reference; e.g. R0001 sec 4.2 / AC-03>\n'
        '- execution_mode: automated | ai | manual | external\n'
        '- required: true | false\n'
        '- precondition: <precondition>\n'
        '- input: <input / condition>\n'
        '- procedure: <test procedure; continue extra lines indented by two spaces>\n'
        '- expected: <expected result, taken from the requirement>\n'
        '- check_points: <what to check>\n'
        '- run_command: <required for automated: the command that runs the test; e.g. node --test tests/login.test.mjs / npm test / go test ./...>\n'
        '\n'
        'Before submitting automated cases, use the source tools to write test code with real assertions or verify existing tests. Pick the language and test framework the project uses.\n'
        'run_command is one executable and its arguments, run at the repository root.\n'
        'Shells, pipes/redirection, inline code and git/network/delete tools are refused. {junit} becomes a JUnit XML report path. Exit code 0 is PASS.\n'
        'Never use a number, prose or missing file as the command. If code cannot be written, do not report completion.\n'
        'Rules: Case IDs are unique within the TS; all cases may be optional. An omitted\n'
        '`required` means true. execution_mode: automated = the server runs run_command,\n'
        'ai = an AI worker checks the case itself and records the result, manual = a person checks it,\n'
        'external = recorded outside. Field\n'
        'names are grammar tokens and are never translated. Executable fields such as cmd/assert/setup\n'
        'are refused in a specification. Derive expected results from the R/approved design/AC/\n'
        'instruction, never from the current implementation, and prefer requirement/AC coverage\n'
        '(normal/negative/boundary/regression) over case count. In JUnit results a case is linked by a\n'
        '`flowgate.case_id` property or a `TC_001` token in the test name. The server computes the\n'
        'overall verdict from the required cases; an overall PASS written anywhere else is not read.\n'
        '\n'
        '-- Only when revising an existing legacy executable TS (no test_contract_version marker), use the grammar below --\n'
        '\n'
        ''
    ),
}

_TS_AUTHORING_TEXT = {
    "ko": (
        "이 TS를 실행 가능한 스펙으로 작성하십시오. FlowGate는 프로젝트 소스 루트에서 이를\n"
        "원격으로 실행합니다 — 로컬에서 실행 중인 서비스가 있다고 가정하지 마십시오. 아래 순서로\n"
        "H2 섹션 세 개를 사용하십시오:\n\n"
        "## 테스트 준비        (선택; 있으면 순서대로 가장 먼저 실행)\n"
        "- cmd: <셸 명령, 한 줄>                          # 준비 단계\n"
        "- 기동: <서버 시작 명령, 백그라운드 실행>        # 오래 떠 있는 서비스\n"
        "- 대기: {PORT}                                    # 127.0.0.1:{PORT} 가 응답할 때까지 대기\n\n"
        "## 테스트 케이스       (필수; 최소 한 개)\n"
        "### TC-1: <제목>\n"
        "- cmd: <요구사항의 실제 결과를 검사하고 불일치 시 0이 아닌 코드로 끝나는 한 줄 명령>\n"
        "- 기대: <검증할 구체적 기대 결과; 예: HTTP 200이고 JSON 필드 enabled가 true>\n"
        "- assert: <mode>:<spec>                          # 선택; native 비교로 판정(아래 6개 mode)\n\n"
        "## 테스트 정리        (선택; 실패해도 항상 실행)\n"
        "- cmd: <정리 명령>\n\n"
        "영어 별칭도 허용됩니다(철자가 달라도 섹션 단위로 둘 다 파싱됩니다):\n"
        "'## Setup' / '## Test Cases' / '## Teardown', 그리고 필드는 '기대' 대신 'expect'\n"
        "(또는 'expected'), '기동' 대신 'start', '대기' 대신 'wait'. 'cmd'는 어느 쪽이든 동일합니다.\n\n"
        "assert 필드는 다음 6개 mode 중 하나로 native 비교합니다(mode 이름은 번역하지 않음):\n"
        "- exit_code:<N>                       예: exit_code:0\n"
        "- stdout_equals:<literal>             예: stdout_equals:ok\n"
        "- stdout_contains:<substring>         예: stdout_contains:\"enabled\":true\n"
        "- stdout_not_contains:<substring>\n"
        "- json_equals:<dotted.path>=<value>   예: json_equals:data.enabled=true\n"
        "- json_subset:<json-object-literal>   예: json_subset:{\"enabled\": true}\n\n"
        "예 — curl로 JSON 응답의 기능 결과를 검증:\n"
        "### TC-2: enabled 플래그가 true로 응답한다\n"
        "- cmd: curl -s http://127.0.0.1:{PORT}/status\n"
        "- 기대: JSON 응답의 data.enabled가 true\n"
        "- assert: json_equals:data.enabled=true\n\n"
        "자리표시자 — {PORT}: FlowGate가 할당하는 포트(환경변수 FLOWGATE_TEST_PORT로도 제공);\n"
        "{SCRATCH}: 실행별 스크래치 디렉터리, 종료 후 삭제(환경변수 FLOWGATE_TEST_SCRATCH).\n"
        "실제 테스트 코드를 이 단계에서 저장소에 커밋하십시오(자동 생성 없음).\n"
        "제한: 케이스 최대 50개, 준비/정리 단계 최대 20개, 서비스 최대 5개.\n\n"
        "테스트 목적은 명령 실행 성공이 아니라 요구사항의 기능 결과 검증입니다. assert 필드를 쓰면\n"
        "native 비교(위 6개 mode)가 그 케이스의 판정을 대체합니다. assert 필드가 없는 케이스는\n"
        "여전히 종료코드로만 판정되므로, 그런 케이스는 cmd 자체가 stdout/JSON/응답 값을 assertion하여\n"
        "불일치 시 0이 아닌 코드로 끝나야 합니다.\n"
        "종료코드 0은 실행 성공일 뿐 기능 정합성의 증거가 아닙니다. 기대값을 실제값에 맞춰 약화하지\n"
        "말고, 결함이 의심되면 제품 코드 수정의 검증 근거가 되게 하십시오. 기대 필드는 assert가\n"
        "검사하는 내용을 사람이 읽을 수 있게 서술하되, prose\n"
        "자체는 기계 비교되지 않습니다. pytest, npm, go, cargo, assertion 스크립트 등 대상에 맞는\n"
        "러너를 쓰십시오. assert 필드가 없는 기존 TS 형식도 계속 지원됩니다.\n\n"
        "{shell_guidance}"
        "cmd는 SOURCE ROOT에서 실행되므로 먼저 서브프로젝트로 cd 하십시오. 예시 —\n"
        "프런트엔드 Vitest 스위트(client_gui/에 위치, 설정은 client_gui/vitest.config.ts):\n\n"
        "## 테스트 준비\n"
        "- cmd: cd client_gui && npm install      # vitest 설치; `npm ci` 대신 install 사용(esbuild lock)\n"
        "## 테스트 케이스\n"
        "### TC-1: 프런트엔드 유닛 스위트가 통과한다\n"
        "- cmd: cd client_gui && npm test         # == `vitest run`; 종료코드 0이면 PASS\n"
        "- 기대: 모든 Vitest 스펙이 통과(종료코드 0)\n"
        "### TC-2: 프런트엔드 타입체크가 깨끗하다\n"
        "- cmd: cd client_gui && npm run typecheck # == `vue-tsc -b`; 종료코드 0이면 PASS\n"
        "- 기대: TS 에러 없음(종료코드 0)\n\n"
        "클라이언트를 건드리는 변경이면 둘을 항상 짝지으십시오: Vitest는 타입체크 없이 트랜스파일하므로\n"
        "타입 에러가 `npm test`는 통과하고 배포 빌드에서만 드러납니다(flowgate.default.0300 B0001 ->\n"
        "NR0003 §4). 타입체크 케이스가 이 틈을 막습니다.\n\n"
        "(`cd X && <runner>`는 cmd.exe와 /bin/sh 양쪽에서 동작하는 유일한 체이닝 형태라\n"
        "예시에서 이 형태를 씁니다.)\n\n"
        "JS 러너를 쓰려면 FlowGate 호스트 PATH에 Node/npm이 있어야 합니다; 새로 받은 소스 트리에는\n"
        "node_modules가 없으므로 위 install 준비 단계가 필요합니다."
    ),
    "ja": (
        "このTSを実行可能なスペックとして作成してください。FlowGateはプロジェクトソースルートから\n"
        "リモートでこれを実行します — ローカルで動いているサービスがあると仮定しないでください。\n"
        "以下の順でH2セクションを3つ使ってください:\n\n"
        "## Setup        (任意; あれば最初に順番に実行)\n"
        "- cmd: <シェルコマンド、1行>                     # 準備ステップ\n"
        "- start: <サーバ起動コマンド、バックグラウンド実行>  # 常駐サービス\n"
        "- wait: {PORT}                                    # 127.0.0.1:{PORT} が応答するまで待機\n\n"
        "## Test Cases       (必須; 最低1件)\n"
        "### TC-1: <タイトル>\n"
        "- cmd: <要件の実際の結果を検査し、不一致なら0以外で終了する1行コマンド>\n"
        "- expect: <検証する具体的な期待結果; 例: HTTP 200かつJSONのenabledがtrue>\n"
        "- assert: <mode>:<spec>                          # 任意; native比較で判定(下記6モード)\n\n"
        "## Teardown        (任意; 失敗しても常に実行)\n"
        "- cmd: <後始末コマンド>\n\n"
        "従来の韓国語のセクション名とフィールド名も引き続き受け付けますが、\n"
        "このロケールでは上記の英語表記を使用してください。\n\n"
        "assertフィールドは次の6モードのいずれかでnative比較します(モード名は翻訳しません):\n"
        "- exit_code:<N>                       例: exit_code:0\n"
        "- stdout_equals:<literal>             例: stdout_equals:ok\n"
        "- stdout_contains:<substring>         例: stdout_contains:\"enabled\":true\n"
        "- stdout_not_contains:<substring>\n"
        "- json_equals:<dotted.path>=<value>   例: json_equals:data.enabled=true\n"
        "- json_subset:<json-object-literal>   例: json_subset:{\"enabled\": true}\n\n"
        "例 — curlでJSON応答の機能結果を検証:\n"
        "### TC-2: enabledフラグがtrueで応答する\n"
        "- cmd: curl -s http://127.0.0.1:{PORT}/status\n"
        "- expect: JSON応答のdata.enabledがtrue\n"
        "- assert: json_equals:data.enabled=true\n\n"
        "プレースホルダ — {PORT}: FlowGateが割り当てるポート(環境変数FLOWGATE_TEST_PORTでも取得可);\n"
        "{SCRATCH}: 実行ごとのスクラッチディレクトリ、終了後に削除(環境変数FLOWGATE_TEST_SCRATCH)。\n"
        "実際のテストコードはこのステップでリポジトリにコミットしてください(自動生成なし)。\n"
        "上限: ケース最大50件、setup/teardownステップ最大20件、サービス最大5件。\n\n"
        "テスト目的はコマンド実行の成功ではなく、要件どおりの機能結果を検証することです。ケースに\n"
        "assertフィールドがあれば、そのnative比較(上記6モード)がそのケースの判定を置き換えます。\n"
        "assertのないケースは引き続き終了コードのみで判定されるため、そのcmd自体がstdout/JSON/\n"
        "応答値をassertし、不一致なら0以外で終了する必要があります。終了コード0は実行成功だけを\n"
        "示し、機能の正しさの証拠ではありません。期待値を実際値に合わせて弱めず、欠陥が疑われる\n"
        "場合は製品コード修正の検証根拠にします。expectはassertが検証する内容を人が読める形で\n"
        "書きますが、prose自体は機械比較されません。assertなしの従来TSも引き続き動作します。\n\n"
        "{shell_guidance}"
        "cmdはSOURCE ROOTで実行されるので、まずサブプロジェクトへcdしてください。例 —\n"
        "フロントエンドVitestスイート(client_gui/にあり、設定はclient_gui/vitest.config.ts):\n\n"
        "## Setup\n"
        "- cmd: cd client_gui && npm install      # vitestをインストール; `npm ci`ではなくinstallを使う(esbuild lock)\n"
        "## Test Cases\n"
        "### TC-1: frontend unit suite is green\n"
        "- cmd: cd client_gui && npm test         # == `vitest run`; 終了コード0でPASS\n"
        "- expect: すべてのVitestスペックが合格(終了コード0)\n"
        "### TC-2: frontend type check is clean\n"
        "- cmd: cd client_gui && npm run typecheck # == `vue-tsc -b`; 終了コード0でPASS\n"
        "- expect: TSエラーなし(終了コード0)\n\n"
        "クライアントに触れる変更では常にこの2つを対にしてください: Vitestは型チェックなしで\n"
        "トランスパイルするため、型エラーが`npm test`では通過しデプロイビルドでのみ表面化します\n"
        "(flowgate.default.0300 B0001 -> NR0003 §4)。typecheckケースがこの隙間を塞ぎます。\n\n"
        "(`cd X && <runner>`はcmd.exeと/bin/shの両方で動く唯一のチェイン形式なので、\n"
        "例ではこの形式を使っています。)\n\n"
        "JSランナーを使うにはFlowGateホストのPATHにNode/npmが必要です; 新規のソースツリーには\n"
        "node_modulesが無いため、上記のinstall準備ステップが必要です。"
    ),
    "en": (
        "Write this TS as an executable spec. FlowGate runs it remotely from the project\n"
        "source root — do NOT assume any locally-running service. Use three H2 sections in\n"
        "this order:\n\n"
        "## Setup        (optional; runs first, in order)\n"
        "- cmd: <shell command, single line>            # setup step\n"
        "- start: <server start command, backgrounded>  # long-lived service\n"
        "- wait: {PORT}                                  # wait until 127.0.0.1:{PORT} accepts\n\n"
        "## Test Cases       (required; at least one case)\n"
        "### TC-1: <title>\n"
        "- cmd: <single-line command that checks the required result and exits nonzero on mismatch>\n"
        "- expect: <specific expected result; e.g. status 200 and JSON field enabled is true>\n"
        "- assert: <mode>:<spec>                          # optional; native comparison (6 modes below)\n\n"
        "## Teardown        (optional; always runs, even on failure)\n"
        "- cmd: <cleanup command>\n\n"
        "Legacy Korean section and field spellings remain accepted, but use the English\n"
        "spellings shown above for this locale.\n\n"
        "The assert field natively compares one of these 6 modes (mode names are never translated):\n"
        "- exit_code:<N>                       e.g. exit_code:0\n"
        "- stdout_equals:<literal>             e.g. stdout_equals:ok\n"
        "- stdout_contains:<substring>         e.g. stdout_contains:\"enabled\":true\n"
        "- stdout_not_contains:<substring>\n"
        "- json_equals:<dotted.path>=<value>   e.g. json_equals:data.enabled=true\n"
        "- json_subset:<json-object-literal>   e.g. json_subset:{\"enabled\": true}\n\n"
        "Example — verify a curl JSON response's functional result:\n"
        "### TC-2: enabled flag responds true\n"
        "- cmd: curl -s http://127.0.0.1:{PORT}/status\n"
        "- expect: JSON response's data.enabled is true\n"
        "- assert: json_equals:data.enabled=true\n\n"
        "Placeholders — {PORT}: port FlowGate allocates (also env FLOWGATE_TEST_PORT);\n"
        "{SCRATCH}: per-run scratch dir, deleted afterward (env FLOWGATE_TEST_SCRATCH).\n"
        "Commit the actual test code to the repo in this step (no auto-generation).\n"
        "Limits: at most 50 cases, 20 setup/teardown steps, 5 services.\n\n"
        "The test goal is to verify required functional results, not merely command execution.\n"
        "When a case has an `assert` field, its native comparison (the 6 modes above) replaces\n"
        "the legacy exit-code verdict for that case. A case without `assert` is still judged by\n"
        "exit code alone, so its cmd itself must assert stdout, JSON, or response values and exit\n"
        "nonzero on mismatch. Exit 0 alone proves only process execution, not feature correctness.\n"
        "Never weaken an expected value to match the actual result; suspected defects should provide\n"
        "evidence for fixing product code. Write expect as the human-readable description of what\n"
        "assert checks; prose itself is not machine-compared. Any suitable runner may be used;\n"
        "legacy TS without assert remains valid.\n\n"
        "{shell_guidance}"
        "Because cmd runs at the SOURCE ROOT, cd into the subproject first. Example — the\n"
        "frontend Vitest suite (lives in client_gui/, config at client_gui/vitest.config.ts):\n\n"
        "## Setup\n"
        "- cmd: cd client_gui && npm install      # installs vitest; use install, NOT `npm ci` (esbuild lock)\n"
        "## Test Cases\n"
        "### TC-1: frontend unit suite is green\n"
        "- cmd: cd client_gui && npm test         # == `vitest run`; PASS iff exit 0\n"
        "- expect: all Vitest specs pass (exit 0)\n"
        "### TC-2: frontend type check is clean\n"
        "- cmd: cd client_gui && npm run typecheck # == `vue-tsc -b`; PASS iff exit 0\n"
        "- expect: no TS errors (exit 0)\n\n"
        "Pair the two whenever a change touches the client: Vitest transpiles without type\n"
        "checking, so a type error passes `npm test` and only surfaces in the deploy build\n"
        "(flowgate.default.0300 B0001 -> NR0003 §4). The typecheck case closes that gap.\n\n"
        "(`cd X && <runner>` is the one chaining form that works on both cmd.exe and /bin/sh,\n"
        "which is why the example uses it.)\n\n"
        "Node/npm must be on the FlowGate host PATH for JS runners; a fresh source tree has\n"
        "no node_modules, so the install setup step above is required."
    ),
}


def _ts_authoring_section(locale: str = "ko") -> str:
    loc = template_provision.normalize_locale(locale)
    host_os = test_command_service.current_os()
    # {PORT}/{SCRATCH} in the text above are literal placeholders shown to the worker,
    # not str.format fields — use a plain marker replace so they survive untouched.
    legacy = _TS_AUTHORING_TEXT[loc].replace("{shell_guidance}", _ts_host_shell_guidance(host_os, loc))
    body = _TS_SPEC_AUTHORING_TEXT[loc] + legacy
    return _section("Test scenario authoring (TS)", body)


# Host-shell guidance.
# Every cmd is spawned with shell=True, so it is interpreted by %COMSPEC% (cmd.exe) on
# Windows and /bin/sh on POSIX. The guide never said which, so workers defaulted to POSIX
# and their commands failed outright once FlowGate moved to a Windows host. State the
# actual host shell and name the idioms that do not survive it.
_TS_WINDOWS_SHELL_GUIDANCE = {
    "ko": (
        "HOST SHELL — 이 FlowGate 호스트는 WINDOWS입니다(os.name=nt). 모든 cmd는 /bin/sh가 아닌\n"
        "cmd.exe로 해석됩니다. POSIX 전용 문법은 여기서 동작하지 않습니다. 쓰지 마십시오: rm -rf\n"
        "(대신 `rmdir /s /q` 또는 `del /q`), ls, cat, grep, touch, which, `export VAR=x`(대신\n"
        "`set VAR=x`), `$VAR`(대신 `%VAR%`), `$(cmd)` 치환, 작은따옴표 'strings'(cmd.exe는 이를\n"
        "벗겨내지 않습니다 — 큰따옴표 사용), `2>/dev/null`(대신 `2>nul`), `&&`로 이어진\n"
        "`source`/`.`, `/`로 시작하는 절대경로. 존재한다면 이식 가능한 대안을 우선하십시오: `&&`\n"
        "체이닝, `cd`, 언어 수준 러너(python -m pytest, npm test, go test)는 두 플랫폼에서 동일하게\n"
        "동작하므로 셸 전용 코드를 쓰기 전에 먼저 검토하십시오. 정말 POSIX 동작이 필요한 단계라면\n"
        "셸 빌트인을 인라인으로 쓰지 말고 저장소에 스크립트로 작성해 PATH에 있는 인터프리터로\n"
        "실행하십시오(예: `python tools/check.py`).\n\n"
    ),
    "ja": (
        "HOST SHELL — このFlowGateホストはWINDOWSです(os.name=nt)。すべてのcmdは/bin/shではなく\n"
        "cmd.exeで解釈されます。POSIX専用の文法はここでは動作しません。使わないでください: rm -rf\n"
        "(代わりに`rmdir /s /q`または`del /q`)、ls、cat、grep、touch、which、`export VAR=x`\n"
        "(代わりに`set VAR=x`)、`$VAR`(代わりに`%VAR%`)、`$(cmd)`置換、シングルクォート\n"
        "'strings'(cmd.exeはこれを取り除きません — ダブルクォートを使用)、`2>/dev/null`\n"
        "(代わりに`2>nul`)、`&&`で連結した`source`/`.`、`/`で始まる絶対パス。存在する場合は\n"
        "移植可能な代替を優先してください: `&&`チェイン、`cd`、言語レベルのランナー\n"
        "(python -m pytest, npm test, go test)は両プラットフォームで同じ動作をするため、\n"
        "シェル専用コードを書く前にまずこちらを検討してください。本当にPOSIXの動作が必要な\n"
        "ステップなら、シェルビルトインをインラインで書かず、リポジトリにスクリプトとして書いて\n"
        "PATH上のインタプリタから実行してください(例: `python tools/check.py`)。\n\n"
    ),
    "en": (
        "HOST SHELL — this FlowGate host is WINDOWS (os.name=nt). Every cmd is interpreted by\n"
        "cmd.exe, NOT /bin/sh. POSIX-only syntax fails here. Do NOT use: rm -rf (use `rmdir /s /q`\n"
        "or `del /q`), ls, cat, grep, touch, which, `export VAR=x` (use `set VAR=x`), `$VAR`\n"
        "(use `%VAR%`), `$(cmd)` substitution, single-quoted 'strings' (cmd.exe does not strip\n"
        "them — use double quotes), `2>/dev/null` (use `2>nul`), `&&`-chained `source`/`.`, and\n"
        "`/`-rooted absolute paths. Portable alternatives are preferred where they exist: `&&`\n"
        "chaining, `cd`, and any language-level runner (python -m pytest, npm test, go test)\n"
        "behave the same on both platforms — reach for those before writing shell-specific code.\n"
        "If a step genuinely needs POSIX semantics, write it as a script in the repo and invoke\n"
        "it through an interpreter that is on PATH (e.g. `python tools/check.py`) rather than\n"
        "inlining shell builtins.\n\n"
    ),
}

_TS_POSIX_SHELL_GUIDANCE = {
    "ko": (
        "HOST SHELL — 이 FlowGate 호스트는 POSIX입니다(os.name=posix). 모든 cmd는 /bin/sh로\n"
        "해석됩니다(bash 아님): [[ ]], 배열, `source`(대신 `.`) 같은 bash 전용 문법을 피하십시오.\n"
        "Windows 전용 문법(%VAR%, `set VAR=x`, 백슬래시 경로, `2>nul`)은 동작하지 않습니다.\n"
        "셸 빌트인보다 언어 수준 러너(python -m pytest, npm test, go test)를 우선하십시오 —\n"
        "이 프로젝트가 나중에 Windows 호스트로 옮겨져도 TS의 이식성이 유지됩니다.\n\n"
    ),
    "ja": (
        "HOST SHELL — このFlowGateホストはPOSIXです(os.name=posix)。すべてのcmdは/bin/shで\n"
        "解釈されます(bashではありません): [[ ]]、配列、`source`(代わりに`.`)のような\n"
        "bash専用文法は避けてください。Windows専用の文法(%VAR%, `set VAR=x`, バックスラッシュ\n"
        "パス, `2>nul`)は動作しません。シェルビルトインより言語レベルのランナー\n"
        "(python -m pytest, npm test, go test)を優先してください — このプロジェクトが\n"
        "将来Windowsホストへ移されてもTSの移植性が保たれます。\n\n"
    ),
    "en": (
        "HOST SHELL — this FlowGate host is POSIX (os.name=posix). Every cmd is interpreted by\n"
        "/bin/sh (NOT bash): avoid bashisms such as [[ ]], arrays, and `source` (use `.`).\n"
        "Windows-only syntax (%VAR%, `set VAR=x`, backslash paths, `2>nul`) will not work.\n"
        "Prefer language-level runners (python -m pytest, npm test, go test) over shell builtins —\n"
        "they keep the TS portable if this project is ever moved to a Windows host.\n\n"
    ),
}


def _ts_host_shell_guidance(host_os: str, locale: str = "ko") -> str:
    """The shell-specific do/don't block, chosen from the host FlowGate actually runs on."""
    loc = template_provision.normalize_locale(locale)
    if host_os == test_command_service.OS_WINDOWS:
        return _TS_WINDOWS_SHELL_GUIDANCE[loc]
    return _TS_POSIX_SHELL_GUIDANCE[loc]


# ── N/T instruction authoring ────────────────────
# When a continuous run chooses "the AI writes it directly" (continuation_instruction_mode = ai_direct),
# advance_workflow SKIPS the server-side auto-complete of N/T instruction heads, so the head
# reaches the worker mention as an N or T. Without a dedicated guide the worker would receive a
# generic new-document mention and might mis-scope the instruction (e.g. an N that fails to name
# what to investigate, or a T with no acceptance criteria). This section tells the worker how to
# AUTHOR the instruction document itself — mirroring _ts_authoring_section's role for TS.
#
# In the default (auto_approved) path N/T are auto-completed server-side and never reach this
# code, so the section is only ever emitted when the flag is on — no regression to managed runs.
_NT_AUTHORING_TYPES = {"N", "T", "T2"}

# This guide was still English-fixed regardless of the worker's requested locale (the regression
# rev2 follow-up). Unlike _ts_authoring_section, the bullet labels below (purpose/background,
# investigation scope, ...) are plain prose headings for the worker to fill in — nothing here is matched
# by a parser — so, unlike the TS grammar tokens, they translate freely per locale.
_NT_AUTHORING_TEXT = {
    "ko": {
        "N": (
            "고정 템플릿을 서버가 내려주는 대신, 이 N(조사지시 / investigation-instruction)을\n"
            "직접 작성하는 것입니다. 이 그룹의 실제 맥락과 그것이 뒷받침하는 요건을 반영하십시오.\n"
            "좋은 N은 아무것도 조사하거나 구현하지 않습니다 — 짝을 이루는 NR이 수행할 조사를\n"
            "지시(DIRECT)할 뿐입니다. 다음을 다루십시오:\n"
            "- 목적/배경: 왜 이 조사가 필요한지(근거가 되는 R/B와 연결).\n"
            "- 조사 범위: NR이 답해야 할 구체적인 질문 + 살펴볼 코드/영역.\n"
            "- 산출물 기대: NR이 도출해야 할 결론(근본 원인, 좌표, 재사용 앵커).\n"
            "지시문으로만 남기십시오: 무엇을 알아내야 하는지만 이름 붙이고, 결과 자체는 이어지는\n"
            "NR에 담으십시오. 이 단계에서 소스 코드를 수정하지 마십시오."
        ),
        "T": (
            "고정 템플릿을 서버가 내려주는 대신, 이 T(작업지시 / work-instruction)를 직접\n"
            "작성하는 것입니다. 이 그룹의 실제 맥락과 선행 조사의 결과를 반영하십시오. 좋은 T는\n"
            "짝을 이루는 TR이 수행할 작업을 지시(DIRECT)합니다. 다음을 다루십시오:\n"
            "- 목적/범위: 무엇을 왜 변경하는지(근거가 되는 R/B + NR과 연결).\n"
            "- 작업 항목: 구체적이고 순서가 있는 작업 항목(건드릴 파일/영역, 접근 방식).\n"
            "- 완료 기준: TR이 완료를 어떻게 증명하는지(GREEN으로 돌려야 할 테스트, 인수 기준).\n"
            "지시문으로만 남기십시오: 작업을 지시하고, 구현과 증거는 이어지는 TR에 담으십시오.\n"
            "이 단계에서 코드를 구현하지 말고 지시 내용만 작성하십시오."
        ),
        "footer": (
            "\n\n멘션에 'Instruction to include next document header' 섹션이 있으면 그 섹션에 주어진\n"
            "다음 문서 헤더(next_type / project / module / group / title / target_id)를 그대로 포함하십시오.\n"
            "멘션이 기존 문서에 직접 작성하라고 지시하면(edit) 그 섹션은 없습니다. 그 문서의 기존 헤더\n"
            "(front matter)를 그대로 두고 다음 문서 헤더를 새로 넣지 마십시오.\n"
            "제출되면 이 지시문은 다른 관리형 지시문과 마찬가지로 자동 승인되며(non-{M,CH}),\n"
            "무인 체인은 짝을 이루는 리포트 단계로 진행됩니다."
        ),
    },
    "ja": {
        "N": (
            "サーバが固定テンプレートを出す代わりに、このN(調査指示 / investigation-instruction)を\n"
            "あなた自身が作成します。このグループの実際の文脈と、それが支える要件を反映してください。\n"
            "良いNは何も調査・実装しません — 対になるNRが行う調査を指示(DIRECT)するだけです。\n"
            "以下をカバーしてください:\n"
            "- 目的/背景: なぜこの調査が必要か(根拠となるR/Bに結び付ける)。\n"
            "- 調査範囲: NRが答えるべき具体的な質問 + 調べるべきコード/領域。\n"
            "- 成果物への期待: NRが導くべき結論(根本原因、座標、再利用アンカー)。\n"
            "あくまで指示文にとどめてください: 何を明らかにすべきかだけを名指しし、結果そのものは\n"
            "後に続くNRに書いてください。このステップではソースコードを変更しないでください。"
        ),
        "T": (
            "サーバが固定テンプレートを出す代わりに、このT(作業指示 / work-instruction)を\n"
            "あなた自身が作成します。このグループの実際の文脈と、先行調査の結果を反映してください。\n"
            "良いTは対になるTRが行う作業を指示(DIRECT)します。以下をカバーしてください:\n"
            "- 目的/範囲: 何をなぜ変更するのか(根拠となるR/B + NRに結び付ける)。\n"
            "- 作業項目: 具体的で順序立った作業項目(触れるファイル/領域、アプローチ)。\n"
            "- 完了基準: TRがどう完了を証明するか(GREENにすべきテスト、受け入れ基準)。\n"
            "あくまで指示文にとどめてください: 作業を指示し、実装と証拠は後に続くTRに書いて\n"
            "ください。このステップではコードを実装せず、指示内容だけを書いてください。"
        ),
        "footer": (
            "\n\nメンションに「Instruction to include next document header」セクションがある場合は、そこに示された\n"
            "次の文書ヘッダー(next_type / project / module / group / title / target_id)をそのまま含めてください。\n"
            "メンションが既存文書への直接作成(edit)を指示している場合、そのセクションはありません。その文書の\n"
            "既存ヘッダー(front matter)をそのまま保ち、次の文書ヘッダーを新たに加えないでください。\n"
            "提出されるとこの指示文は他の管理下の指示文と同様に自動承認され\n"
            "(non-{M,CH})、無人チェーンは対になるレポート段階へ進みます。"
        ),
    },
    "en": {
        "N": (
            "You are authoring this N (investigation-instruction) directly instead of\n"
            "the server emitting a fixed template. Reflect the actual context of this group and\n"
            "the requirement it serves. A good N does NOT investigate or implement anything — it\n"
            "DIRECTS the investigation the paired NR will carry out. Cover:\n"
            "- Purpose/background: why this investigation is needed (tie it to the driving R/B).\n"
            "- Investigation scope: the concrete questions the NR must answer + the code/areas to inspect.\n"
            "- Expected output: what the NR should conclude (root cause, coordinates, reuse anchors).\n"
            "Keep it an instruction: name what to find out, not the findings themselves — those\n"
            "belong in the NR that follows. Do NOT modify source code in this step."
        ),
        "T": (
            "You are authoring this T (work-instruction) directly instead of the server\n"
            "emitting a fixed template. Reflect the actual context of this group and the findings\n"
            "of the preceding investigation. A good T DIRECTS the work the paired TR will carry\n"
            "out. Cover:\n"
            "- Purpose/scope: what change is being made and why (tie it to the driving R/B + NR).\n"
            "- Work items: the concrete, ordered work items (files/areas to touch, the approach).\n"
            "- Completion criteria: how the TR proves it is done (tests to run GREEN, acceptance checks).\n"
            "Keep it an instruction: direct the work; the implementation + evidence belong in the\n"
            "TR that follows. Do NOT implement the code in this step — write the directive."
        ),
        "footer": (
            "\n\nWhen the mention has an 'Instruction to include next document header' section, include the\n"
            "next-document header exactly as given there (next_type / project / module / group / title / target_id).\n"
            "When the mention asks you to write into an existing document (edit), it has no such section: keep\n"
            "that document's existing header (front matter) as it is and add no next-document header.\n"
            "On submit this instruction is auto-approved (non-{M,CH}) like any managed instruction and\n"
            "the unmanned chain proceeds to its paired report step."
        ),
    },
}


def _nt_authoring_section(scope_type: str, locale: str = "ko") -> str:
    """Authoring guidance for an instruction document the worker writes directly (N or T)."""
    stype = (scope_type or "").upper()
    loc = template_provision.normalize_locale(locale)
    texts = _NT_AUTHORING_TEXT[loc]
    if stype == "T2":
        body = {
            "ko": ("이 T2 반영지시를 직접 작성합니다. 짝인 TR2 반영안이 만들 edit-spec의 "
                   "대상 파일, 변경 목적, 안전 조건, 검증 기준을 명시하십시오. "
                   "source는 읽어도 되지만 직접 수정하지 마십시오. 구현은 승인 시 서버가 수행합니다."),
            "ja": ("この T2 反映指示を直接作成します。対になる TR2 反映案の edit-spec に "
                   "対象ファイル、変更目的、安全条件、検証基準を指定してください。"
                   "ソースの読み取りは可能ですが、直接変更しないでください。"),
            "en": ("Write this T2 apply instruction directly. Specify the "
                   "target files, purpose, safety conditions, and validation criteria "
                   "for the paired TR2 edit-spec (the apply proposal). Read source as needed but do not "
                   "modify it; the server applies the approved proposal."),
        }[loc]
    else:
        body = texts["N"] if stype == "N" else texts["T"]
    body += texts["footer"]
    return _section(f"Instruction authoring ({stype})", body)
