// The test report as the server writes it and as the window reads it back, and the verdict each report row shows.
import { describe, expect, it } from 'vitest'
import { toTestSpecDocument } from '@/features/document'
import { testCaseKey, testEvidenceLink, testReportRows, testReportVerdicts } from '@/features/documentWindow/specialDocumentModel'
import { REPORT, PENDING, EN_TITLE, EN_REPORT, JA_TITLE, JA_PENDING, REPORT_RECORD, ESCAPES_TITLE, ESCAPES_REPORT, ESCAPES_RECORD, ESCAPES_UNLABELED } from '@testkit/seed/features/documentWindow/testReportFixtures'

describe('the test report as saved', () => {
  it('reads the Case table and the evidence of a report the server wrote; the facts it does not show are let through', () => {
    expect(testReportRows(REPORT)).toEqual([
      {
        caseId: 'C-1',
        title: null,
        status: 'PASS',
        required: true,
        executionMode: 'automated',
        expected: '대시보드',
        actual: '줄1\n줄2 | 파이프',
        evidence: [
          { kind: 'url', value: 'https://ci.example/1', label: '로그' },
          { kind: 'file', value: 'out.txt', label: null },
        ],
        defectRef: null,
      },
      { caseId: 'C-2', title: '잠긴 계정', status: 'FAIL', required: false, executionMode: 'manual', expected: '잠김 안내', actual: '오류', evidence: [], defectRef: 'B-7' },
    ])
    // CRLF, frontmatter and a report without the Basis section read the same.
    const withoutBasis = REPORT.slice(0, REPORT.indexOf('\n## Test Basis'))
    expect(testReportRows(`---\ntitle: x\n---\n${withoutBasis}`.replace(/\n/g, '\r\n'))).toEqual(testReportRows(REPORT))
    // Read against its record (as the window does), the same rows.
    expect(testReportRows(REPORT, null, REPORT_RECORD)).toEqual(testReportRows(REPORT))
  })

  it('the first heading is the report document title the window knows; without one, any title of the server form', () => {
    expect(testReportRows(REPORT, '테스트 레포트 — 로그인 시나리오')).toEqual(testReportRows(REPORT))
    expect(testReportRows(REPORT, '다른 레포트')).toBeNull()
    expect(testReportRows(REPORT.replace('# 테스트 레포트 — 로그인 시나리오', '# 로그인 시나리오 검수본'))).toBeNull()
  })

  it('a report that names its scenario by its card (spaces in the name) reads the same', () => {
    const named = (text: string) => text.replace('TS flowgate.v02.0053.0022-TS revision 1', 'F3-2(로그인 시나리오 작성)의 시나리오 revision 1')
    expect(named(REPORT)).not.toBe(REPORT)
    expect(testReportRows(named(REPORT))).toEqual(testReportRows(REPORT))
    expect(testReportRows(named(PENDING))).toEqual(testReportRows(PENDING))
  })

  it('reads the report of a run without a result yet: its Cases, a verdict only where the text has one', () => {
    expect(testReportRows(PENDING)!.map((row) => [row.caseId, row.status, row.required, row.expected, row.actual])).toEqual([
      ['C-1', null, true, '대시보드', null],
      ['C-2', 'FAIL', true, '잠김 안내', null],
    ])
  })

  it("reads the server's en and ja reports too", () => {
    const rows = testReportRows(EN_REPORT, EN_TITLE)!
    expect(rows.map((row) => [row.caseId, row.title, row.status, row.required, row.executionMode, row.actual, row.defectRef])).toEqual([
      ['C-1', 'Login | ok', 'PASS', true, 'automated', 'line1\nline2', null],
      ['C-2', 'Locked', 'FAIL', false, 'manual', 'error', 'B-7'],
      ['C-3', null, 'NOT_RUN', true, null, null, null],
    ])
    expect(testReportRows(JA_PENDING, JA_TITLE)!.map((row) => [row.caseId, row.status, row.required])).toEqual([
      ['C-1', 'PASS', true],
      ['C-2', null, true],
      ['C-3', 'FAIL', false],
    ])
  })

  it("a url evidence label may hold ': ' — the address is what follows the last ': ' and the label is kept whole", () => {
    const evidence = testReportRows(EN_REPORT, EN_TITLE)![0].evidence
    expect(evidence).toEqual([
      { kind: 'url', value: 'https://ci.example/jobs/17', label: 'CI: job 17' },
      { kind: 'url', value: 'https://ci.example/raw', label: null },
      // Any other evidence is its text as written (the view shows `label: value` the same way).
      { kind: 'log', value: 'repro: 3 of 3: failed', label: null },
      { kind: 'text', value: 'plain', label: null },
    ])
    expect(evidence.map(testEvidenceLink)).toEqual(['https://ci.example/jobs/17', 'https://ci.example/raw', null, null])
    // A url item with no web address to tell apart is its text, never a link.
    const unclear = testReportRows(EN_REPORT.replace('[url] https://ci.example/raw', '[url] CI job page (see board)'), EN_TITLE)![0].evidence[1]
    expect(unclear).toEqual({ kind: 'url', value: 'CI job page (see board)', label: null })
    expect(testEvidenceLink(unclear)).toBeNull()
    for (const value of ['javascript:alert(1)', 'ci.example/jobs/17', 'https://ci.example/a b']) expect(testEvidenceLink({ kind: 'url', value })).toBeNull()
    expect(testEvidenceLink({ kind: 'text', value: 'https://ci.example/1' })).toBeNull()
  })

  it('an edited cell or evidence is what the rows say', () => {
    const edited = REPORT.replace('| 오류 | **FAIL** | B-7 |', '| 잠김 화면 대신 오류 | **BLOCKED** | B-8 |').replace('- C-2 (FAIL)\n  - 없음', '- C-2 (FAIL)\n  - [log] 재현: 3회')
    const row = testReportRows(edited)![1]
    expect([row.actual, row.status, row.defectRef, row.evidence]).toEqual(['잠김 화면 대신 오류', 'BLOCKED', 'B-8', [{ kind: 'log', value: '재현: 3회', label: null }]])
  })

  it('any text out of the report shape answers null (the window shows it as written)', () => {
    const note = 'Review note: reproduce on staging before release'
    const outOfShape = [
      `${REPORT}\n검수 메모: 수동 확인\n`, // a paragraph
      REPORT.replace('## TS에 없는 결과 (unmapped)', '## 검수 의견\n\n- 확인함\n\n## TS에 없는 결과 (unmapped)'), // a section of one's own
      REPORT.replace('| **FAIL** | B-7 |', '| **FAIL** |'), // a broken row
      REPORT.replace('- C-2 (FAIL)', '- C-3 (FAIL)'), // evidence of a Case not in the table
      REPORT.replace('  - 없음', '  - 메모: 다시 볼 것'), // a line of one's own under a Case
      REPORT.replace('- X-9 · FAIL · junit.xml (unknown_case_id)', '- 다시 확인 필요'), // an item of one's own
      REPORT.replace('- basis_id: `b-1`', '- 메모: b-1'), // a Basis line of one's own
      REPORT.replace('> 결과 기록: run-1', '결과 기록: run-1'), // the heading lines
      PENDING.replace('*이 레포트는', '이 레포트는'),
      '# 레포트\n\n자유 형식\n',
      '',
      // Notes in the server's own markup: a quote, a heading, an italic line by the footer.
      REPORT.replace('\n\n## 요약', `\n> ${note}\n\n## 요약`),
      REPORT.replace('\n\n## 요약', `\n\n# ${note}\n\n## 요약`),
      REPORT.replace('\n\n## Test Basis', `\n\n*${note}*\n\n## Test Basis`),
      `${REPORT}\n*${note}*\n`,
      PENDING.replace('\n\n## Case별 상태', `\n> ${note}\n\n## Case별 상태`),
      `${PENDING}\n*${note}*\n`,
      // A note inside a line the view does not show.
      REPORT.replace('**FAIL** — 시험 gate', `**FAIL** — ${note}`),
      REPORT.replace('source: git_revision=abc123', `source: git_revision=abc123, ${note}`),
      REPORT.replace('이전 기록에서 유지: run-0', `이전 기록에서 유지: run-0 ${note}`),
      REPORT.replace('| 전체 | 2 | 1 |', '| 전체 | 2 (검토) | 1 |'),
      REPORT.replace('(unknown_case_id)', '(검토 필요)'),
      REPORT.replace('2 → FAIL, PASS', '2 → FAIL, PASS — 검토'),
      REPORT.replace('- current_source: 현재 소스와 같음', `- current_source: ${note}`),
      REPORT.replace('**FAIL** — 시험 gate 미통과 · 다음 단계 진행 차단', '**FAIL** — 시험 gate 통과'), // gate words of another verdict
      // A cell the view could not say as written: a verdict, a required word, a mode of one's own.
      REPORT.replace('| **FAIL** | B-7 |', '| **REVIEW_REQUIRED** | B-7 |'),
      REPORT.replace('| **FAIL** | B-7 |', '| FAIL | B-7 |'),
      REPORT.replace('| 잠긴 계정 | 선택 |', '| 잠긴 계정 | required after review |'),
      REPORT.replace('| manual |', '| manual (review) |'),
      PENDING.replace('| 대기 (PENDING) |', '| REVIEW_REQUIRED |'),
      PENDING.replace('| 잠긴 계정 | 필수 |', '| 잠긴 계정 | 필수 (검토 후) |'),
      EN_REPORT.replace('| Locked | optional |', '| Locked | required after review |'),
    ]
    for (const text of outOfShape) {
      expect([REPORT, PENDING, EN_REPORT]).not.toContain(text)
      expect(testReportRows(text)).toBeNull()
      expect(testReportRows(text, null, REPORT_RECORD)).toBeNull()
    }
  })

  it("a cell's escapes are undone once: a value holding `\\|` keeps it", () => {
    // The table is split on its borders only; `\\|` is then `\|` and `\|` is `|` — title, expected, actual, defect alike.
    for (const record of [ESCAPES_RECORD, null]) {
      const rows = testReportRows(ESCAPES_UNLABELED, ESCAPES_TITLE, record)!
      expect(rows.map((row) => [row.caseId, row.title, row.defectRef])).toEqual([
        ['C-1', 'Pattern \\|', 'ref \\|'],
        ['C-2', 'Locked', null],
      ])
    }
    // What only the record can say: a `<br>` and a `-` it holds as text (without it, a line break and empty).
    const exact = testReportRows(ESCAPES_REPORT, ESCAPES_TITLE, ESCAPES_RECORD)![0]
    expect([exact.expected, exact.actual]).toEqual(['-', 'got a|b <br> as text\nline 2'])
    const read = testReportRows(ESCAPES_UNLABELED, ESCAPES_TITLE)![0]
    expect([read.expected, read.actual]).toEqual([null, 'got a|b \n as text\nline 2'])
    // A cell edited with ✎ (not the record's value) is read by the server's escapes, once.
    const edited = ESCAPES_REPORT.replace('| error |', '| edited \\\\| kept a\\|b |')
    expect(edited).not.toBe(ESCAPES_REPORT)
    expect(testReportRows(edited, ESCAPES_TITLE, ESCAPES_RECORD)![1].actual).toBe('edited \\| kept a|b')
  })

  it('evidence: an item the record holds as written is that item; a label holding `\\|` cannot be told without it', () => {
    const evidence = testReportRows(ESCAPES_REPORT, ESCAPES_TITLE, ESCAPES_RECORD)![0].evidence
    expect(evidence).toEqual([
      { kind: 'url', value: 'https://ci.example/a|b', label: 'CI \\| job: 17' },
      { kind: 'log', value: 'x \\| y', label: 'grep a\\|b' },
      { kind: 'text', value: 'plain', label: null },
    ])
    expect(evidence.map(testEvidenceLink)).toEqual(['https://ci.example/a|b', null, null])
    // Without the record: a url item's label is all before its address, as written; the address's escapes undone.
    expect(testReportRows(ESCAPES_UNLABELED, ESCAPES_TITLE)![0].evidence[0]).toEqual({ kind: 'url', value: 'https://ci.example/a|b', label: 'CI \\| job: 17' })
    // Any other item with an escape before its last ': ' may hold it in its label: shown as written (null).
    expect(testReportRows(ESCAPES_REPORT, ESCAPES_TITLE)).toBeNull()
    // An edited item the record does not hold, read by the escapes.
    const edited = ESCAPES_REPORT.replace('  - [text] plain', '  - [text] 재현: a \\\\| b')
    expect(testReportRows(edited, ESCAPES_TITLE, ESCAPES_RECORD)![0].evidence[2]).toEqual({ kind: 'text', value: '재현: a \\| b', label: null })
  })

  it('who checked a Case and when are free text on the server (spaces, " / "): held to the record, not to a form', () => {
    // The server's report with `QA / night shift / 2026-10-11 10:00:00 KST` and `Test Engineer / 2026-10-11 10:05:00`.
    expect(testReportRows(ESCAPES_REPORT, ESCAPES_TITLE, ESCAPES_RECORD)!.map((row) => row.caseId)).toEqual(['C-1', 'C-2'])
    expect(testReportRows(ESCAPES_UNLABELED, ESCAPES_TITLE)!.map((row) => row.caseId)).toEqual(['C-1', 'C-2'])
    const note = 'Review note: recheck on staging'
    for (const text of [
      ESCAPES_REPORT.replace('10:00:00 KST', `10:00:00 KST — ${note}`), // a word of one's own in the line
      ESCAPES_REPORT.replace('· Test Engineer / ', '· Someone Else / '), // a checker that is not the record's
      ESCAPES_REPORT.replace('- C-2 (PASS) · Test Engineer / 2026-10-11 10:05:00', '- C-2 (PASS)'), // one taken out
      REPORT.replace('· runner / 2026-10-11T10:00:00', `· ${note}`),
    ]) {
      expect([ESCAPES_REPORT, REPORT]).not.toContain(text)
      expect(testReportRows(text, null, text.startsWith('# 테스트 레포트 — Login') ? ESCAPES_RECORD : REPORT_RECORD)).toBeNull()
    }
    // A Case the record does not hold cannot be held to it.
    expect(testReportRows(ESCAPES_REPORT, ESCAPES_TITLE, { storedRows: ESCAPES_RECORD.storedRows.slice(0, 1), rows: [] })).toBeNull()
    // The valid result stands in for a Case the report's run does not hold (as for its verdict).
    expect(testReportRows(ESCAPES_REPORT, ESCAPES_TITLE, { storedRows: ESCAPES_RECORD.storedRows.slice(0, 1), rows: ESCAPES_RECORD.storedRows })).not.toBeNull()
  })
})

describe('the verdict a report row shows', () => {
  const row = (caseId: string, status: string | null) => ({
    caseId,
    title: null,
    status,
    required: true,
    executionMode: null,
    expected: null,
    actual: null,
    evidence: [],
    defectRef: null,
    checkedBy: null,
    checkedAt: null,
  })

  it("is the record's: the report's own run first, then the valid result for a Case that run does not hold", () => {
    // A stale report (its run FAIL, the valid result on the live source NOT_RUN) and a Case kept from an earlier record.
    const verdicts = testReportVerdicts({ storedRows: [row('C-1', 'FAIL')], rows: [row('C-1', 'NOT_RUN'), row('C-2', 'PASS')] })
    expect([...verdicts]).toEqual([
      ['C-1', 'FAIL'],
      ['C-2', 'PASS'],
    ])
    // A Case the record has nothing for has no verdict (not run); the text's verdict word plays no part.
    expect(verdicts.get(testCaseKey('C-3'))).toBeUndefined()
    expect(testReportVerdicts({ storedRows: [], rows: [] }).size).toBe(0)
  })

  it('matches Case IDs as the server does (test_spec_service case_id_key)', () => {
    expect(['TC-1', 'tc-001', ' tc_0001 ', 'TC-1'].map(testCaseKey)).toEqual(['TC-1', 'TC-1', 'TC-1', 'TC-1'])
    expect(['TC-0', 'TC-000', 'LOGIN', 'a-b-1', 'C-10'].map(testCaseKey)).toEqual(['TC-0', 'TC-0', 'LOGIN', 'A-B-1', 'C-10'])
    expect(testReportVerdicts({ storedRows: [row('tc_002', 'BLOCKED')], rows: [] }).get(testCaseKey('TC-2'))).toBe('BLOCKED')
  })

  it("reads a report answer's stored run apart from its valid result", () => {
    const read = toTestSpecDocument({
      ok: true,
      kind: 'TSR',
      doc_id: 'flowgate.v02.0053.0023-TSR',
      contract_version: 2,
      report: { run_id: 'run-1', overall: 'FAIL', cases: [{ case_no: 'C-1', case_status: 'FAIL', required: true }] },
      effective_result: { summary: { overall: 'NOT_RUN' }, cases: [{ case_id: 'C-1', status: 'NOT_RUN', required: true }] },
    })
    expect(read.rows.map((item) => [item.caseId, item.status])).toEqual([['C-1', 'NOT_RUN']])
    expect(read.storedRows.map((item) => [item.caseId, item.status])).toEqual([['C-1', 'FAIL']])
    expect(testReportVerdicts(read).get('C-1')).toBe('FAIL')
  })
})
