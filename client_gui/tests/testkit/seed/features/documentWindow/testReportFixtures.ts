// Test report texts and records the test report specs read: what the server writes into a report file, in ko, en and ja.
import { toTestSpecDocument } from '@/features/document'

// What the server writes into a report file (test_spec_service render_report_markdown /
// render_pending_report_markdown, ko), from one result record.
export const REPORT = `# 테스트 레포트 — 로그인 시나리오

> 문서 성격: 시험성적서 (TS flowgate.v02.0053.0022-TS revision 1 의 Case ID별 결과)
> 결과 기록: run-1 · 기록 시각 2026-10-11T10:00:00
> 종합 판정(서버 계산, 필수 Case 기준): **FAIL** — 시험 gate 미통과 · 다음 단계 진행 차단

## 요약

| 구분 | 전체 | PASS | FAIL | BLOCKED | NOT_RUN |
|---|---|---|---|---|---|
| 전체 | 2 | 1 | 1 | 0 | 0 |
| 필수 | 1 | 1 | 0 | 0 | 0 |
| 선택 | 1 | 0 | 1 | 0 | 0 |

## Case별 결과

| Case | 제목 | 필수 | 방식 | 기대 결과 | 실제 결과 | 판정 | 결함/참조 |
|---|---|---|---|---|---|---|---|
| C-1 | - | 필수 | automated | 대시보드 | 줄1<br>줄2 \\| 파이프 | **PASS** | - |
| C-2 | 잠긴 계정 | 선택 | manual | 잠김 안내 | 오류 | **FAIL** | B-7 |

## Evidence 및 source identity

- C-1 (PASS) · runner / 2026-10-11T10:00:00
  - [url] 로그: https://ci.example/1
  - [file] out.txt
  - source: git_revision=abc123
  - 이전 기록에서 유지: run-0
- C-2 (FAIL)
  - 없음

## TS에 없는 결과 (unmapped)

- X-9 · FAIL · junit.xml (unknown_case_id)

## 중복 매핑 (mapping conflict)

- C-2: 2 → FAIL, PASS

*이 시험성적서는 결과 기록 run-1 로부터 FlowGate가 조립했다. 종합 판정은 문서 본문이 아니라 서버 기록으로 결정된다.*

## Test Basis

- basis_id: \`b-1\`
- source_fingerprint: \`0123abcd\`
- current_source: 현재 소스와 같음
`

export const PENDING = `# 테스트 레포트 — 로그인 시나리오

> 문서 성격: 시험성적서 (TS flowgate.v02.0053.0022-TS revision 1 의 Case ID별 결과)
> 시험 run: run-2 · 접수 시각 2026-10-11T11:00:00
> 상태: **시험 실행 중** — Case 결과 0/1건 반영. 남은 Case가 끝나면 결과가 기록되고 종합 판정이 정해진다.

## Case별 상태

| Case | 제목 | 필수 | 방식 | 기대 결과 | 상태 |
|---|---|---|---|---|---|
| C-1 | 올바른 비밀번호 | 필수 | automated | 대시보드 | 대기 (PENDING) |
| C-2 | 잠긴 계정 | 필수 | manual | 잠김 안내 | FAIL (이전 기록 유지) |

*이 레포트는 시험 run run-2 접수 시 FlowGate가 만들었다. 종합 판정은 결과가 기록된 뒤 서버 기록으로 결정된다.*
`

// The server's own output (render_report_markdown + _tsr_basis_section, render_pending_report_markdown run on
// a scratch copy of the server functions) in its other locales: an en result report with a url evidence label
// holding ': ', and a ja report of a running run.
export const EN_TITLE = 'Test Report — 로그인 시나리오'
export const EN_REPORT = `# Test Report — 로그인 시나리오

> Document: test report (per-Case-ID results of TS flowgate.v02.0053.0022-TS revision 1)
> Result record: run-1 · recorded at 2026-10-11T10:00:00+09:00
> Overall (server-computed from required cases): **NOT_RUN** — test gate NOT passed · next step blocked

## Summary

| Scope | Total | PASS | FAIL | BLOCKED | NOT_RUN |
|---|---|---|---|---|---|
| All | 3 | 1 | 1 | 0 | 1 |
| Required | 2 | 1 | 0 | 0 | 1 |
| Optional | 1 | 0 | 1 | 0 | 0 |

## Results by Case

| Case | Title | Required | Mode | Expected | Actual | Verdict | Defect/ref |
|---|---|---|---|---|---|---|---|
| C-1 | Login \\| ok | required | automated | dashboard | line1<br>line2 | **PASS** | - |
| C-2 | Locked | optional | manual | lock notice | error | **FAIL** | B-7 |
| C-3 | - | required | - | - | - | **NOT_RUN** | - |

## Evidence and source identity

- C-1 (PASS) · runner-1 / 2026-10-11T10:00:00+09:00
  - [url] CI: job 17: https://ci.example/jobs/17
  - [url] https://ci.example/raw
  - [log] repro: 3 of 3: failed
  - [text] plain
  - source: git_revision=abc123, runner=pytest
  - carried over from run-0
- C-2 (FAIL)
  - none
- C-3 (NOT_RUN) · runner-1
  - none

## Results not in the TS (unmapped)

- X-9 · FAIL · junit.xml (unknown_case_id)
- - · PASS · suite > test a (missing_case_id)

## Duplicate mappings (mapping conflict)

- C-2: 2 → FAIL, PASS

*FlowGate assembled this test report from result record run-1. The overall verdict is decided by the server record, not by this text.*

## Test Basis

- basis_id: \`b-1\`
- source_fingerprint: \`0123456789ab\`
- git_revision: \`abc123\` (dirty)
- measured_at: 2026-10-11T09:58:00+09:00
- test_assets.manifest_hash: \`mh1\`
- execution_run: \`run-1\`
- current_source: the source changed after execution; this result is not valid for the current source — run again (fingerprint_changed, assets_changed)
`

export const JA_TITLE = 'テストレポート — 로그인 시나리오'
export const JA_PENDING = `# テストレポート — 로그인 시나리오

> 文書種別: 試験成績書 (TS flowgate.v02.0053.0022-TS revision 1 のCase ID別結果)
> 試験run: run-2 · 受付時刻 2026-10-11T09:59:00+09:00
> 状態: **試験実行中** — Case結果 1/2件反映。残りのCaseが終わると結果が記録され総合判定が決まる。

## Case別状態

| Case | タイトル | 必須 | 方式 | 期待結果 | 状態 |
|---|---|---|---|---|---|
| C-1 | Login | 必須 | automated | dashboard | PASS (今回のrun結果) |
| C-2 | Locked | 必須 | manual | lock notice | 待機 (PENDING) |
| C-3 | Other | 任意 | automated | - | FAIL (以前の記録を維持) |

*このレポートは試験run run-2 の受付時にFlowGateが作成した。総合判定は結果記録後にサーバー記録で決まる。*
`

// What `/test-document` answers for REPORT: its run's rows (who checked each Case and when, its evidence).
export const REPORT_RECORD = toTestSpecDocument({
  kind: 'TSR',
  doc_id: 'r',
  contract_version: 2,
  report: {
    run_id: 'run-1',
    cases: [
      {
        case_no: 'C-1',
        case_status: 'PASS',
        expect: '대시보드',
        actual: '줄1\n줄2 | 파이프',
        checked_by: 'runner',
        checked_at: '2026-10-11T10:00:00',
        evidence: [
          { kind: 'url', label: '로그', value: 'https://ci.example/1' },
          { kind: 'file', value: 'out.txt' },
        ],
      },
      { case_no: 'C-2', case_title: '잠긴 계정', case_status: 'FAIL', expect: '잠김 안내', actual: '오류', defect_ref: 'B-7' },
    ],
  },
})

// the server's output (render_report_markdown on a scratch copy of the server function)
// for values that hold its cell escapes as text — a `\|` (a literal pipe in a regex), `a|b`, a `<br>` as text,
// a `-` value, labels with `\|` — and who checked / when with spaces and ' / ' (normalize_results takes any
// text); ESCAPES_RECORD is its record as `/test-document` answers it.
export const ESCAPES_TITLE = '테스트 레포트 — Login'
export const ESCAPES_REPORT = `# 테스트 레포트 — Login

> 문서 성격: 시험성적서 (TS flowgate.v02.0053.0022-TS revision 1 의 Case ID별 결과)
> 결과 기록: run-1 · 기록 시각 2026-10-11T10:00:00+09:00
> 종합 판정(서버 계산, 필수 Case 기준): **FAIL** — 시험 gate 미통과 · 다음 단계 진행 차단

## 요약

| 구분 | 전체 | PASS | FAIL | BLOCKED | NOT_RUN |
|---|---|---|---|---|---|
| 전체 | 2 | 1 | 1 | 0 | 0 |
| 필수 | 1 | 0 | 1 | 0 | 0 |
| 선택 | 1 | 1 | 0 | 0 | 0 |

## Case별 결과

| Case | 제목 | 필수 | 방식 | 기대 결과 | 실제 결과 | 판정 | 결함/참조 |
|---|---|---|---|---|---|---|---|
| C-1 | Pattern \\\\| | 필수 | automated | - | got a\\|b <br> as text<br>line 2 | **FAIL** | ref \\\\| |
| C-2 | Locked | 선택 | manual | lock notice | error | **PASS** | - |

## Evidence 및 source identity

- C-1 (FAIL) · QA / night shift / 2026-10-11 10:00:00 KST
  - [url] CI \\| job: 17: https://ci.example/a\\|b
  - [log] grep a\\|b: x \\\\| y
  - [text] plain
- C-2 (PASS) · Test Engineer / 2026-10-11 10:05:00
  - 없음

## TS에 없는 결과 (unmapped)

- 없음

## 중복 매핑 (mapping conflict)

- 없음

*이 시험성적서는 결과 기록 run-1 로부터 FlowGate가 조립했다. 종합 판정은 문서 본문이 아니라 서버 기록으로 결정된다.*
`
export const ESCAPES_RECORD = toTestSpecDocument({
  kind: 'TSR',
  doc_id: 'r',
  contract_version: 2,
  report: {
    run_id: 'run-1',
    cases: [
      {
        case_no: 'C-1',
        case_title: 'Pattern \\|',
        case_status: 'FAIL',
        expect: '-',
        actual: 'got a|b <br> as text\nline 2',
        required: true,
        execution_mode: 'automated',
        defect_ref: 'ref \\|',
        checked_by: 'QA / night shift',
        checked_at: '2026-10-11 10:00:00 KST',
        evidence: [
          { kind: 'url', label: 'CI \\| job: 17', value: 'https://ci.example/a|b' },
          { kind: 'log', label: 'grep a\\|b', value: 'x \\| y' },
          { kind: 'text', value: 'plain' },
        ],
      },
      {
        case_no: 'C-2',
        case_title: 'Locked',
        case_status: 'PASS',
        expect: 'lock notice',
        actual: 'error',
        required: false,
        execution_mode: 'manual',
        checked_by: 'Test Engineer',
        checked_at: '2026-10-11 10:05:00',
        evidence: [],
      },
    ],
  },
})
/** ESCAPES_REPORT without the one evidence line only the record can tell (a label holding `\|`). */
export const ESCAPES_UNLABELED = ESCAPES_REPORT.replace('  - [log] grep a\\|b: x \\\\| y\n', '')
