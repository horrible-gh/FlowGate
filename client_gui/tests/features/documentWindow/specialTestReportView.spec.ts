// F81: a TSR reads the shared scenario list. Recorded results, counts and comments come from the server; the report is read only.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { DocumentWindows, closeAllDocumentWindows, closeDocumentWindow, openDocumentWindow } from '@/features/documentWindow'
import { DOCUMENT_WINDOW_POLL_MS, DOCUMENT_WINDOW_REFRESH_COALESCE_MS } from '@/features/documentWindow/useDocumentWindowEvents'
import { setCurrentUser } from '@/core/auth/currentUser'
import { apiFake, type Reply, type RouteHandle } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { cardContext } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { documentWindowStore, type DocumentWindowStore } from '@testkit/seed/features/documentWindow/documentWindowStore'
import {
  RECORDS,
  REPORT,
  REPORT_FILE,
  REPORT_PASS_FILE,
  REPORT_PENDING_FILE,
  passReport,
  reportAnswer,
  scenarioReport,
} from '@testkit/seed/features/documentWindow/specialDocumentWindowFixtures'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const TEST_READ = 'GET /api/v1/documents/:doc/test-document'
const PLAN_READ = 'GET /api/v1/documents/:doc/work-plan'

/** The test-document answer per document: a function, so a test can change what the server says next. */
const answers = new Map<string, () => Reply>()
let store: DocumentWindowStore
let reportRoute: RouteHandle
let clock: FakeClock | null = null

beforeEach(async () => {
  closeAllDocumentWindows()
  setCurrentUser({ username: 'worker', email: null, isAdmin: false })
  store = documentWindowStore()
  for (const [id, fields] of Object.entries(RECORDS)) store.record(id, fields)
  store.files.set(REPORT, REPORT_FILE)
  answers.clear()
  answers.set(REPORT, () => apiFake.ok(reportAnswer({ scenario_report: scenarioReport() })))
  reportRoute = apiFake.on(TEST_READ, (request) => {
    const reply = answers.get(request.path.split('/')[4] ?? '')
    return reply ? reply() : httpError(404)
  })
  apiFake.on(PLAN_READ, () => httpError(404))
  await mountApp(DocumentWindows, { locale: 'ko' })
})

afterEach(() => {
  clock?.restore()
  clock = null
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
/** Document type codes the operator never sees (TSR, TS, TR, T, D, … next to text or alone). */
const TYPE_CODE = /(^|[^A-Za-z0-9])(WP|TSC|TSR|TS|TR2|TR|NR|DS|DB|T2|D|L|P|N|T|R)(?=$|[^A-Za-z0-9])/
/** What the panel shows as text plus every tooltip and label in it. */
function shown(panel: HTMLElement): string {
  const titles = [...panel.querySelectorAll<HTMLElement>('[title]')].map((node) => node.getAttribute('title'))
  const labels = [...panel.querySelectorAll<HTMLElement>('[aria-label]')].map((node) => node.getAttribute('aria-label'))
  return [panel.textContent ?? '', ...titles, ...labels].join('\n')
}

/** Each row: its case, the recorded result the server holds, and the 실시 the list draws from it (or the live run's mark). */
const results = (panel: HTMLElement) => qa(panel, 'test-scenario-row').map(row => [
  row.getAttribute('data-case'), row.getAttribute('data-result'), text(q(row, 'test-scenario-execution')),
])
const tally = (panel: HTMLElement, word: string) => text(q(panel, `test-scenario-tally-${word}`))
const RECORDED = [['C-1', 'pass', '실시'], ['C-2', 'fail', '실시']]

describe('test report in the document window: the record decides the verdict', () => {
  it('shows the shared scenario list with recorded results, evidence counts and overall comment; the review result waits for the review', async () => {
    const panel = await open(REPORT)
    expect(q(panel, 'test-report-panel')).not.toBeNull()
    expect(text(q(panel, 'test-scenario-tally'))).toContain('2 케이스')
    expect(['pass', 'fail', 'not_run'].map(word => tally(panel, word))).toEqual(['합격 0', '불합격 0', '미실시 2'])
    expect(q(panel, 'test-scenario-tally-skipped')).toBeNull()
    expect(q(panel, 'test-scenario-tally-broken')).toBeNull()
    expect(results(panel)).toEqual(RECORDED)
    const rows = qa(panel, 'test-scenario-row')
    expect(rows.map(row => text(row.querySelector('.tsl-title')))).toEqual(['올바른 비밀번호', '잠긴 계정'])
    expect(qa(panel, 'test-scenario-result').map(text)).toEqual(['미실시', '미실시'])
    expect(q(rows[0], 'test-scenario-execution')!.getAttribute('title')).toBe('runner')
    expect(q(rows[0], 'test-scenario-evidence')!.getAttribute('title')).toBe('증거 파일 2')
    expect(q(panel, 'test-scenario-remarks')).toBeNull()
    expect(text(q(panel, 'test-scenario-comment'))).toContain('두 케이스를 확인했습니다.')
    expect(panel.textContent).not.toContain('run-1')
    expect(q(panel, 'test-report-panel')!.querySelectorAll('button, a')).toHaveLength(0)
    expect(shown(panel)).not.toMatch(TYPE_CODE)
  })

  it('a report cannot be edited even if opened in edit mode, and reopened results still come from the server', async () => {
    const panel = await open(REPORT, 'edit')
    expect(q(panel, 'document-window-textarea')).toBeNull()
    expect(q(panel, 'document-window-save')).toBeNull()
    expect(results(panel)).toEqual(RECORDED)
    expect(store.saves()).toEqual([])
    expect(store.files.get(REPORT)).toBe(REPORT_FILE)
    closeDocumentWindow(REPORT)
    await settle(3)
    const again = await open(REPORT)
    expect(results(again)).toEqual(RECORDED)
    expect(reportRoute.requests.every((request) => request.path.includes(REPORT))).toBe(true)
    expect(store.saves()).toEqual([])
  })

  it('changing a verdict word in the report text cannot override the recorded case verdicts', async () => {
    const edited = REPORT_FILE.replace('| 오류 | **FAIL** | B-7 |', '| 오류 | **PASS** | B-7 |')
    expect(edited).not.toBe(REPORT_FILE)
    store.files.set(REPORT, edited)
    const panel = await open(REPORT)
    await waitUntil(() => expect(results(panel)).toEqual(RECORDED))
    expect(tally(panel, 'not_run')).toBe('미실시 2')
    expect(store.saves()).toEqual([])
  })

  it('marks a stale report while retaining the scenario report rows and tally', async () => {
    answers.set(REPORT, () => apiFake.ok(reportAnswer({
      basis_valid: false,
      effective_result: { summary: { overall: 'NOT_RUN', counts: { total: 2, pass: 0, fail: 0, blocked: 0, not_run: 2 } }, cases: [] },
      scenario_report: scenarioReport(),
    })))
    const panel = await open(REPORT)
    expect(results(panel)).toEqual(RECORDED)
    expect(panel.querySelector('[data-key="test.stale"]')!.getAttribute('title')).toBe('지금 소스와 다른 결과입니다')
    expect(tally(panel, 'not_run')).toBe('미실시 2')
  })

  it('a live run shows the reported case and marks the pending case running, whatever the text says', async () => {
    store.files.set(REPORT, REPORT_PENDING_FILE.replace('| 대시보드 | 대기 (PENDING) |', '| 대시보드 | PASS (이번 run 결과) |'))
    answers.set(REPORT, () => apiFake.ok(reportAnswer({
      active_run: { run_id: 'run-2', status: 'running', phase: 'executing', case_total: 2, selected_case_ids: ['C-1', 'C-2'] },
      pending_case_ids: ['C-2'],
      progress: { automated_total: 2, automated_completed: 1 },
      scenario_report: scenarioReport('fail', 'not_run', null),
    })))
    const panel = await open(REPORT)
    expect(results(panel)).toEqual([['C-1', 'fail', '실시'], ['C-2', 'not_run', '실행 중']])
    expect(panel.querySelector('[data-key="test.running"]')!.getAttribute('title')).toBe('실행 중 1/2')
    expect(q(panel, 'test-scenario-comment')).toBeNull()
  })

  it('unstructured report text cannot replace the recorded rows or introduce a separate body', async () => {
    const edited = `${REPORT_FILE}\n검수 메모: 잠긴 계정은 수동으로 다시 확인했다.\n`
    store.files.set(REPORT, edited)
    const panel = await open(REPORT)
    expect(results(panel)).toEqual(RECORDED)
    expect(q(panel, 'md-viewer')).toBeNull()
    expect(panel.textContent).not.toContain('검수 메모:')
    expect(store.files.get(REPORT)).toBe(edited)
  })

  it('a rerun of a passed report: progress leads while it is live, and the new results return when done', async () => {
    clock = fakeClock()
    const period = async () => {
      await clock!.advance(DOCUMENT_WINDOW_POLL_MS + DOCUMENT_WINDOW_REFRESH_COALESCE_MS + 200)
      await settle(3)
    }
    store.files.set(REPORT, REPORT_PASS_FILE)
    answers.set(REPORT, () => apiFake.ok(reportAnswer({ report: passReport, scenario_report: scenarioReport('pass', 'pass') })))
    const panel = await open(REPORT)
    expect(results(panel)).toEqual([['C-1', 'pass', '실시'], ['C-2', 'pass', '실시']])
    expect(tally(panel, 'not_run')).toBe('미실시 2')

    store.files.set(REPORT, REPORT_PENDING_FILE)
    answers.set(REPORT, () => apiFake.ok(reportAnswer({
      active_run: { run_id: 'run-2', status: 'running', phase: 'executing', case_total: 2, selected_case_ids: ['C-1', 'C-2'] },
      pending_case_ids: ['C-1', 'C-2'],
      progress: { automated_total: 2, automated_completed: 0 },
      scenario_report: scenarioReport('not_run', 'not_run', null),
    })))
    await period()
    await waitUntil(() => expect(results(panel)).toEqual([['C-1', 'not_run', '실행 중'], ['C-2', 'not_run', '실행 중']]))
    expect(panel.querySelector('[data-key="test.running"]')!.textContent).toBe('⋯0/2')
    expect(tally(panel, 'pass')).toBe('합격 0')

    store.files.set(REPORT, REPORT_FILE)
    answers.set(REPORT, () => apiFake.ok(reportAnswer({ scenario_report: scenarioReport() })))
    await period()
    await waitUntil(() => expect(results(panel)).toEqual(RECORDED))
    expect(panel.querySelector('[data-key="test.running"]')).toBeNull()
    expect(tally(panel, 'not_run')).toBe('미실시 2')
  })
})
