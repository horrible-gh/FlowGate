// F81: reports are read-only and recorded scenario rows override saved Markdown. The older report parser
// remains the fallback when the response contains no rows; verify it does not reinterpret invalid or escaped text.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { DocumentWindows, closeAllDocumentWindows, closeDocumentWindow, openDocumentWindow } from '@/features/documentWindow'
import { setCurrentUser } from '@/core/auth/currentUser'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { cardContext } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { documentWindowStore, type DocumentWindowStore } from '@testkit/seed/features/documentWindow/documentWindowStore'
import {
  ESCAPED_FILE,
  RECORDS,
  REPORT,
  REPORT_FILE,
  SPEC,
  scenarioReport,
  specAnswer,
  escapedRecord,
  reportAnswer,
} from '@testkit/seed/features/documentWindow/specialDocumentWindowFixtures'
import { toTestSpecDocument } from '@/features/document'
import { testReportRows, testReportTextRows } from '@/features/documentWindow/specialDocumentModel'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const TEST_READ = 'GET /api/v1/documents/:doc/test-document'
const PLAN_READ = 'GET /api/v1/documents/:doc/work-plan'

const answers = new Map<string, () => Reply>()
let store: DocumentWindowStore

beforeEach(async () => {
  closeAllDocumentWindows()
  setCurrentUser({ username: 'worker', email: null, isAdmin: false })
  store = documentWindowStore()
  for (const [id, fields] of Object.entries(RECORDS)) store.record(id, fields)
  store.files.set(REPORT, REPORT_FILE)
  answers.clear()
  answers.set(REPORT, () => apiFake.ok(reportAnswer({ scenario_report: scenarioReport() })))
  apiFake.on(TEST_READ, (request) => {
    const reply = answers.get(request.path.split('/')[4] ?? '')
    return reply ? reply() : httpError(404)
  })
  apiFake.on(PLAN_READ, () => httpError(404))
  await mountApp(DocumentWindows, { locale: 'ko' })
})

afterEach(() => {
  closeAllDocumentWindows()
  setCurrentUser(null)
  document.body.querySelectorAll('.ui-modal-overlay').forEach((node) => node.remove())
})

// --- DOM helpers (the windows are teleported to <body>) ---------------------------------------------------

function panelOf(docId: string): HTMLElement {
  const panel = [...document.body.querySelectorAll<HTMLElement>('.ui-modeless-panel')].find((node) =>
    node.querySelector(`[data-test="document-window"][data-doc="${docId}"]`),
  )
  if (!panel) throw new Error(`no window for ${docId}`)
  return panel
}
const q = (root: ParentNode, id: string) => root.querySelector<HTMLElement>(`[data-test="${id}"]`)
const qa = (root: ParentNode, id: string) => [...root.querySelectorAll<HTMLElement>(`[data-test="${id}"]`)]
const text = (node: Element | null) => (node?.textContent ?? '').replace(/\s+/g, ' ').trim()
async function open(docId: string, mode: 'view' | 'edit' = 'view'): Promise<HTMLElement> {
  openDocumentWindow(docId, mode, { card: cardContext(docId) })
  await waitUntil(() => panelOf(docId))
  await settle(3)
  return panelOf(docId)
}
const displayed = (panel: HTMLElement) => qa(panel, 'test-scenario-row').map(row => [
  row.getAttribute('data-case'), text(row.querySelector('.tsl-title')), row.getAttribute('data-result'),
])
const recorded = [
  ['C-1', '올바른 비밀번호', 'pass'], ['C-2', '잠긴 계정', 'fail'],
]

const NOTE = 'Review note: reproduce on staging before release'
describe('noncanonical report text cannot override recorded results', () => {
  it.each([
    ['a quote line before the summary', REPORT_FILE.replace('\n\n## 요약', `\n> ${NOTE}\n\n## 요약`)],
    ['a heading before the summary', REPORT_FILE.replace('\n\n## 요약', `\n\n# ${NOTE}\n\n## 요약`)],
    ['an italic line by the footer', REPORT_FILE.replace(/\n$/, `\n*${NOTE}*\n`)],
    ['a verdict of its own', REPORT_FILE.replace('| 오류 | **FAIL** |', '| 오류 | **REVIEW_REQUIRED** |')],
    ['a required word of its own', REPORT_FILE.replace('| 잠긴 계정 | 필수 |', '| 잠긴 계정 | required after review |')],
    ['a mode of its own', REPORT_FILE.replace('| 필수 | manual |', '| 필수 | manual (review) |')],
  ])('a report text with %s is not parsed as a canonical report; its recorded rows stay unchanged', async (_case, edited) => {
    expect(edited).not.toBe(REPORT_FILE)
    expect(testReportRows(edited)).toBeNull()
    store.files.set(REPORT, edited)
    const panel = await open(REPORT)
    expect(displayed(panel)).toEqual(recorded)
    expect(q(panel, 'document-window-textarea')).toBeNull()
    expect(q(panel, 'document-window-save')).toBeNull()
    expect(store.files.get(REPORT)).toBe(edited)
    expect(store.saves()).toEqual([])
    closeDocumentWindow(REPORT)
    await settle(3)
    const again = await open(REPORT)
    expect(displayed(again)).toEqual(recorded)
  })
})

describe('fallback report text evidence and escaped cells', () => {
  it('a malformed URL stays data and the read-only report never renders an evidence link', async () => {
    const edited = REPORT_FILE.replace('  - [url] 로그: https://ci.example/1', '  - [url] 로그: 빌드 화면 참고')
    const rows = testReportRows(edited)
    expect(rows?.[0].evidence).toContainEqual({ kind: 'url', label: null, value: '로그: 빌드 화면 참고' })
    store.files.set(REPORT, edited)
    const panel = await open(REPORT)
    expect(displayed(panel)).toEqual(recorded)
    expect(q(panel, 'test-scenario-list')!.querySelectorAll('a')).toHaveLength(0)
  })

  it('an older report without recorded rows preserves escaped titles and results from its saved table', async () => {
    const record = toTestSpecDocument(reportAnswer({ report: escapedRecord }))
    const rows = testReportRows(ESCAPED_FILE, null, record)!
    expect(rows.map(row => row.caseId)).toEqual(['C-1', 'C-2'])
    expect(rows[0]).toMatchObject({ title: 'Pattern \\|', expected: 'match \\|', actual: 'actual \\| and a|b', defectRef: 'ref \\|' })
    expect(rows[0].evidence).toEqual([
      { kind: 'url', label: 'CI \\| job: 17', value: 'https://ci.example/a|b' },
      { kind: 'log', label: 'grep a\\|b', value: 'x \\| y' },
    ])
    const edited = ESCAPED_FILE.replace('| 잠김 안내 | 오류 |', '| 잠김 안내 | 오류 \\\\| 재현 |')
    expect(edited).not.toBe(ESCAPED_FILE)
    expect(testReportRows(edited, null, record)?.[1].actual).toBe('오류 \\| 재현')
    const legacy = [
      '| Case | Name | Result | exit | Duration |',
      '|---|---|---|---|---|',
      '| C-1 | Pattern \\| | pass | 0 | 0.1s |',
      '| C-2 | 잠긴 계정 | fail | 1 | 0.2s |',
    ].join('\n')
    expect(testReportTextRows(legacy)?.map(row => [row.caseId, row.title, row.result])).toEqual([
      ['C-1', 'Pattern |', 'pass'], ['C-2', '잠긴 계정', 'fail'],
    ])
    store.files.set(REPORT, legacy)
    answers.set(REPORT, () => apiFake.ok(reportAnswer({ contract_version: 1, report: { cases: [] } })))
    const panel = await open(REPORT)
    await waitUntil(() => expect(displayed(panel)).toEqual([['C-1', 'Pattern |', 'pass'], ['C-2', '잠긴 계정', 'fail']]))
    expect(store.saves()).toEqual([])
  })

  it('a changed checker line is not canonical against the stored record, and a rowless malformed report lists the planned cases', async () => {
    const edited = ESCAPED_FILE.replace('· Test Engineer / 2026-10-11 10:05:00', '· Test Engineer / 2026-10-11 10:05:00 — 재확인 필요')
    expect(edited).not.toBe(ESCAPED_FILE)
    const record = toTestSpecDocument(reportAnswer({ report: escapedRecord }))
    expect(testReportRows(edited, null, record)).toBeNull()
    // A body with no valid case table is not used to invent recorded results.
    const malformed = '# 테스트 레포트\n\n재확인 필요'
    expect(testReportTextRows(malformed)).toBeNull()
    store.files.set(REPORT, malformed)
    answers.set(REPORT, () => apiFake.ok(reportAnswer({ report: { cases: [] } })))
    answers.set(SPEC, () => apiFake.ok(specAnswer()))
    const panel = await open(REPORT)
    await waitUntil(() => expect(displayed(panel)).toEqual([
      ['C-1', '올바른 비밀번호', 'not_run'], ['C-2', '잠긴 계정', 'not_run'],
    ]))
    expect(store.saves()).toEqual([])
  })
})
