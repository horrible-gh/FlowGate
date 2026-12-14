// Stored texts and server answers of the special documents in the document window: a work plan, a test scenario, a test
// report (and its variants: a passed run, a pending run, texts the server cannot read as its table, escaped cells) and the
// records they sit under. The texts are the server's own renderings of the records below.
export const PLAN = 'flowgate.v02.0053.0021-WP'
export const SPEC = 'flowgate.v02.0053.0022-TS'
export const REPORT = 'flowgate.v02.0053.0023-TSR'
export const LEGACY = 'flowgate.v02.0053.0024-TS'
export const EMPTY_SPEC = 'flowgate.v02.0053.0025-TS'
export const ORDER = 'flowgate.v02.0053.0026-T'

export const FRONT = '---\ntitle: 테스트 시나리오\n---'

/** The document records the special windows read. */
export const RECORDS: Record<string, Record<string, unknown>> = {
  [PLAN]: { doc_id: PLAN, type_code: 'WP', title: '작업계획 — 설계 2장 · 작업 1세트', status: 'open', doc_review_status: 'pending_review' },
  [SPEC]: { doc_id: SPEC, type_code: 'TS', title: '로그인 시나리오', status: 'open', doc_review_status: 'approved' },
  [REPORT]: { doc_id: REPORT, type_code: 'TSR', title: '테스트 레포트 — 로그인 시나리오', status: 'open', doc_review_status: 'pending_review' },
  [LEGACY]: { doc_id: LEGACY, type_code: 'TS', title: '옛 시나리오', status: 'closed', doc_review_status: 'approved' },
  [EMPTY_SPEC]: { doc_id: EMPTY_SPEC, type_code: 'TS', title: '시나리오', status: 'draft', doc_review_status: null },
  [ORDER]: { doc_id: ORDER, type_code: 'T', title: '작업지시', status: 'closed', doc_review_status: 'approved' },
}

/** A work plan body with two design sheets, one work set and its result. */
export function planBody(note = '화면 설계'): Record<string, unknown> {
  return {
    wp_version: 2,
    counted_types: ['D', 'T', 'TS'],
    quantities: { D: { count: 2, unit: 'sheet' }, T: { count: 1, unit: 'set' }, TS: { count: 0, unit: 'set' } },
    steps: [
      { key: 'D#1', card_id: 'D#1', type: 'D', ordinal: 1, pair_role: 'single', provider_id: 'claude', note, review_count: 2, locked: false },
      { key: 'D#2', card_id: 'D#2', type: 'D', ordinal: 2, pair_role: 'single', provider_id: null, review_count: 0, locked: false },
      { key: 'T#1', card_id: 'T#1', type: 'T', ordinal: 1, pair_key: 'TR#1', pair_role: 'instruction', provider_id: 'codex', review_count: 0, pre_instruction_text: '# 지시', locked: false },
      { key: 'TR#1', card_id: 'T#1', type: 'TR', ordinal: 1, pair_key: 'T#1', pair_role: 'result', provider_id: 'codex', review_count: 0, locked: false },
    ],
  }
}

export function planAnswer(body: Record<string, unknown>): Record<string, unknown> {
  return {
    ok: true,
    doc_id: PLAN,
    title: '작업계획 — 설계 2장 · 작업 1세트',
    revision_no: 2,
    editable: true,
    body,
    assignment_summary: [
      { provider_id: 'claude', display_name: 'Claude', step_count: 1 },
      { provider_id: 'codex', display_name: 'Codex', step_count: 2 },
    ],
    step_execution_status: [{ step_key: 'T#1', card_id: 'T#1', started: true }],
    totals: { design_sheets: 2, work_sets: 1, steps: 4 },
  }
}

/** A test scenario answer (`GET …/test-document`) with two Cases; fields override any of them. */
export function specAnswer(fields: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    ok: true,
    kind: 'TS',
    doc_id: SPEC,
    contract_version: 2,
    title: '로그인 시나리오',
    intro: '로그인 화면을 확인한다.',
    doc_review_status: 'approved',
    cases: [
      { case_id: 'C-1', title: '올바른 비밀번호', category: 'normal', execution_mode: 'automated', required: true, procedure: '1. 로그인', expected: '대시보드', input: '' },
      { case_id: 'C-2', title: '잠긴 계정', category: 'negative', execution_mode: 'manual', required: false, expected: '잠김 안내' },
    ],
    effective_result: {
      summary: { overall: 'FAIL', counts: { total: 2, pass: 1, fail: 1, blocked: 0, not_run: 0 } },
      cases: [
        { case_id: 'C-1', status: 'PASS', required: true },
        { case_id: 'C-2', status: 'FAIL', required: false },
      ],
    },
    basis_valid: false,
    ...fields,
  }
}

/** A test report answer (`GET …/test-document`) of a failed run; fields override any of it. */
export function reportAnswer(fields: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    ok: true,
    kind: 'TSR',
    doc_id: REPORT,
    contract_version: 2,
    target_ts: SPEC,
    doc_review_status: 'pending_review',
    report: {
      run_id: 'run-1',
      overall: 'FAIL',
      summary: { counts: { total: 2, pass: 1, fail: 1, blocked: 0, not_run: 0 }, required_counts: { total: 2, pass: 1, fail: 1, blocked: 0, not_run: 0 } },
      cases: [
        {
          case_no: 'C-1',
          case_title: '올바른 비밀번호',
          case_status: 'PASS',
          expect: '대시보드',
          actual: '대시보드',
          required: true,
          execution_mode: 'automated',
          checked_by: 'runner',
          evidence: [
            { kind: 'url', value: 'https://ci.example/1', label: '로그' },
            { kind: 'url', value: 'https://ci.example/jobs/17', label: 'CI: job 17' },
          ],
        },
        { case_no: 'C-2', case_title: '잠긴 계정', case_status: 'FAIL', expect: '잠김 안내', actual: '오류', required: true, execution_mode: 'manual', defect_ref: 'B-7' },
      ],
      unmapped: [],
      conflicts: [],
    },
    gate: { applies: true, passed: false, overall: 'FAIL' },
    ...fields,
  }
}

/** The record of an earlier run that passed. */
export const passReport = {
  run_id: 'run-0',
  overall: 'PASS',
  summary: { counts: { total: 2, pass: 2, fail: 0, blocked: 0, not_run: 0 }, required_counts: { total: 2, pass: 2, fail: 0, blocked: 0, not_run: 0 } },
  cases: [
    { case_no: 'C-1', case_title: '올바른 비밀번호', case_status: 'PASS', expect: '대시보드', actual: '대시보드', required: true, execution_mode: 'automated', checked_by: 'runner' },
    { case_no: 'C-2', case_title: '잠긴 계정', case_status: 'PASS', expect: '잠김 안내', actual: '잠김 안내', required: true, execution_mode: 'manual' },
  ],
  unmapped: [],
  conflicts: [],
}

const REPORT_HEAD = (run: string, overall: string, gate: string) =>
  `# 테스트 레포트 — 로그인 시나리오

> 문서 성격: 시험성적서 (TS ${SPEC} revision 1 의 Case ID별 결과)
> 결과 기록: ${run} · 기록 시각 2026-10-11T10:00:00
> 종합 판정(서버 계산, 필수 Case 기준): **${overall}** — ${gate}
`
const REPORT_TAIL = (run: string) => `
## TS에 없는 결과 (unmapped)

- 없음

## 중복 매핑 (mapping conflict)

- 없음

*이 시험성적서는 결과 기록 ${run} 로부터 FlowGate가 조립했다. 종합 판정은 문서 본문이 아니라 서버 기록으로 결정된다.*
`

/** A failed report as the server writes it. */
export const REPORT_FILE = `${REPORT_HEAD('run-1', 'FAIL', '시험 gate 미통과 · 다음 단계 진행 차단')}
## 요약

| 구분 | 전체 | PASS | FAIL | BLOCKED | NOT_RUN |
|---|---|---|---|---|---|
| 전체 | 2 | 1 | 1 | 0 | 0 |
| 필수 | 2 | 1 | 1 | 0 | 0 |
| 선택 | 0 | 0 | 0 | 0 | 0 |

## Case별 결과

| Case | 제목 | 필수 | 방식 | 기대 결과 | 실제 결과 | 판정 | 결함/참조 |
|---|---|---|---|---|---|---|---|
| C-1 | 올바른 비밀번호 | 필수 | automated | 대시보드 | 대시보드 | **PASS** | - |
| C-2 | 잠긴 계정 | 필수 | manual | 잠김 안내 | 오류 | **FAIL** | B-7 |

## Evidence 및 source identity

- C-1 (PASS) · runner
  - [url] 로그: https://ci.example/1
  - [url] CI: job 17: https://ci.example/jobs/17
  - source: git_revision=abc123
- C-2 (FAIL)
  - 없음
${REPORT_TAIL('run-1')}`

/** A passed report as the server writes it. */
export const REPORT_PASS_FILE = `${REPORT_HEAD('run-0', 'PASS', '시험 gate 통과')}
## 요약

| 구분 | 전체 | PASS | FAIL | BLOCKED | NOT_RUN |
|---|---|---|---|---|---|
| 전체 | 2 | 2 | 0 | 0 | 0 |
| 필수 | 2 | 2 | 0 | 0 | 0 |
| 선택 | 0 | 0 | 0 | 0 | 0 |

## Case별 결과

| Case | 제목 | 필수 | 방식 | 기대 결과 | 실제 결과 | 판정 | 결함/참조 |
|---|---|---|---|---|---|---|---|
| C-1 | 올바른 비밀번호 | 필수 | automated | 대시보드 | 대시보드 | **PASS** | - |
| C-2 | 잠긴 계정 | 필수 | manual | 잠김 안내 | 잠김 안내 | **PASS** | - |

## Evidence 및 source identity

- C-1 (PASS) · runner
  - [url] 로그: https://ci.example/1
  - source: git_revision=abc123
- C-2 (PASS)
  - 없음
${REPORT_TAIL('run-0')}`

/** A report of a run that is still waiting for its results. */
export const REPORT_PENDING_FILE = `# 테스트 레포트 — 로그인 시나리오

> 문서 성격: 시험성적서 (TS ${SPEC} revision 1 의 Case ID별 결과)
> 시험 run: run-2 · 접수 시각 2026-10-11T11:00:00
> 상태: **시험 대기/실행 중** — 결과가 기록되면 이 레포트가 갱신된다. 아직 판정이 없다.

## Case별 상태

| Case | 제목 | 필수 | 방식 | 기대 결과 | 상태 |
|---|---|---|---|---|---|
| C-1 | 올바른 비밀번호 | 필수 | automated | 대시보드 | 대기 (PENDING) |
| C-2 | 잠긴 계정 | 필수 | manual | 잠김 안내 | 대기 (PENDING) |

*이 레포트는 시험 run run-2 접수 시 FlowGate가 만들었다. 종합 판정은 결과가 기록된 뒤 서버 기록으로 결정된다.*
`

/** A report whose values hold their cell escapes: a literal pipe, a pipe in a label and in a url, and checkers with spaces. */
export const ESCAPED_FILE = `# 테스트 레포트 — 로그인 시나리오

> 문서 성격: 시험성적서 (TS ${SPEC} revision 1 의 Case ID별 결과)
> 결과 기록: run-1 · 기록 시각 2026-10-11T10:00:00
> 종합 판정(서버 계산, 필수 Case 기준): **FAIL** — 시험 gate 미통과 · 다음 단계 진행 차단

## 요약

| 구분 | 전체 | PASS | FAIL | BLOCKED | NOT_RUN |
|---|---|---|---|---|---|
| 전체 | 2 | 1 | 1 | 0 | 0 |
| 필수 | 2 | 1 | 1 | 0 | 0 |
| 선택 | 0 | 0 | 0 | 0 | 0 |

## Case별 결과

| Case | 제목 | 필수 | 방식 | 기대 결과 | 실제 결과 | 판정 | 결함/참조 |
|---|---|---|---|---|---|---|---|
| C-1 | Pattern \\\\| | 필수 | automated | match \\\\| | actual \\\\| and a\\|b | **PASS** | ref \\\\| |
| C-2 | 잠긴 계정 | 필수 | manual | 잠김 안내 | 오류 | **FAIL** | B-7 |

## Evidence 및 source identity

- C-1 (PASS) · QA / night shift / 2026-10-11 10:00:00 KST
  - [url] CI \\| job: 17: https://ci.example/a\\|b
  - [log] grep a\\|b: x \\\\| y
- C-2 (FAIL) · Test Engineer / 2026-10-11 10:05:00
  - 없음

## TS에 없는 결과 (unmapped)

- 없음

## 중복 매핑 (mapping conflict)

- 없음

*이 시험성적서는 결과 기록 run-1 로부터 FlowGate가 조립했다. 종합 판정은 문서 본문이 아니라 서버 기록으로 결정된다.*
`

/** The server's record of ESCAPED_FILE. */
export const escapedRecord = {
  run_id: 'run-1',
  overall: 'FAIL',
  summary: { counts: { total: 2, pass: 1, fail: 1, blocked: 0, not_run: 0 }, required_counts: { total: 2, pass: 1, fail: 1, blocked: 0, not_run: 0 } },
  cases: [
    {
      case_no: 'C-1',
      case_title: 'Pattern \\|',
      case_status: 'PASS',
      expect: 'match \\|',
      actual: 'actual \\| and a|b',
      required: true,
      execution_mode: 'automated',
      defect_ref: 'ref \\|',
      checked_by: 'QA / night shift',
      checked_at: '2026-10-11 10:00:00 KST',
      evidence: [
        { kind: 'url', label: 'CI \\| job: 17', value: 'https://ci.example/a|b' },
        { kind: 'log', label: 'grep a\\|b', value: 'x \\| y' },
      ],
    },
    {
      case_no: 'C-2',
      case_title: '잠긴 계정',
      case_status: 'FAIL',
      expect: '잠김 안내',
      actual: '오류',
      required: true,
      execution_mode: 'manual',
      defect_ref: 'B-7',
      checked_by: 'Test Engineer',
      checked_at: '2026-10-11 10:05:00',
      evidence: [],
    },
  ],
  unmapped: [],
  conflicts: [],
}

/** F81's server scenario_report, shared by TS and TSR. The rows, not the report Markdown, are authoritative. */
export function scenarioReport(
  first: 'pass' | 'fail' | 'not_run' = 'pass',
  second: 'pass' | 'fail' | 'not_run' = 'fail',
  overallComment: string | null = '두 케이스를 확인했습니다.',
): Record<string, unknown> {
  const results = [first, second]
  return {
    run_id: 'run-1',
    counts: { total: 2, pass: results.filter(r => r === 'pass').length, fail: results.filter(r => r === 'fail').length,
      skip: 0, not_run: results.filter(r => r === 'not_run').length },
    overall_comment: overallComment,
    cases: [
      { case_id: 'C-1', title: '올바른 비밀번호', check: 'code', checker: null, result: first,
        result_by: first === 'not_run' ? null : { kind: 'ai', name: 'runner' }, open_remarks: 0, resolved_remarks: 0,
        evidence: { input: 0, log: 2, output: 0, total: 2 } },
      { case_id: 'C-2', title: '잠긴 계정', check: 'manual', checker: 'human', result: second,
        result_by: second === 'not_run' ? null : { kind: 'human', name: 'worker' }, open_remarks: 1, resolved_remarks: 0,
        evidence: { input: 0, log: 0, output: 0, total: 0 } },
    ],
  }
}
