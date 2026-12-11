// A test report in the document window, as the App Shell mounts it (DocumentWindows): the overall verdict, the gate, the
// tiles and one row per Case come from the server's record. A report's text is its saved text: ✎ saves it and the view shows
// it back, also after the window is opened again, while the verdict, the gate and each Case's verdict stay the record's.
// A live run leads with its progress; a passed report comes back when its rerun is done.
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
  answers.set(REPORT, () => apiFake.ok(reportAnswer()))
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
async function click(node: HTMLElement | null) {
  if (!node) throw new Error('nothing to click')
  node.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  await settle(3)
}
async function type(node: HTMLElement | null, value: string) {
  const area = node as HTMLTextAreaElement
  area.value = value
  area.dispatchEvent(new Event('input', { bubbles: true }))
  await settle(3)
}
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

describe('test report in the document window: the record decides the verdict', () => {
  it('shows the overall verdict, the gate, the tiles and one row per Case', async () => {
    const panel = await open(REPORT)
    expect(q(panel, 'test-report-panel')).not.toBeNull()
    const overall = q(panel, 'test-report-overall')!
    expect(overall.getAttribute('data-tone')).toBe('danger')
    expect(text(overall)).toBe('✕실패')
    expect(q(panel, 'test-report-gate')!.getAttribute('title')).toBe('관문 막힘')
    expect(['total', 'pass', 'fail', 'blocked', 'not_run'].map((key) => text(q(panel, `test-report-tile-${key}`)))).toEqual(['2Σ', '1✓', '1✕', '0!', '0–'])
    expect(q(panel, 'test-report-tile-fail')!.getAttribute('title')).toBe('실패')
    expect(text(q(panel, 'test-report-scope'))).toBe('필수 1/2 통과')

    const rows = qa(panel, 'test-report-row')
    expect(rows.map((row) => [row.getAttribute('data-case-id'), row.classList.contains('tsr-row--bad')])).toEqual([
      ['C-1', false],
      ['C-2', true],
    ])
    expect(qa(panel, 'test-report-row-verdict').map((node) => node.getAttribute('title'))).toEqual(['통과', '실패'])
    // Evidence links: the label is kept whole even when it holds ': ', the address is the item's own.
    const links = [...rows[0].querySelectorAll('a')]
    expect(links.map((link) => [link.textContent, link.getAttribute('href'), link.getAttribute('rel')])).toEqual([
      ['로그', 'https://ci.example/1', 'noopener noreferrer'],
      ['CI: job 17', 'https://ci.example/jobs/17', 'noopener noreferrer'],
    ])
    expect(text(rows[1])).toContain('⚑ B-7')
    // No run id, Basis hash or rerun control in the view.
    expect(panel.textContent).not.toContain('run-1')
    expect(q(panel, 'test-report-panel')!.querySelectorAll('button')).toHaveLength(0)
    expect(shown(panel)).not.toMatch(TYPE_CODE)
  })

  it('✎ on a test report: Save writes the report text, and the view shows it back and after the window is opened again', async () => {
    const panel = await open(REPORT)
    await click(q(panel, 'document-window-edit'))
    const area = q(panel, 'document-window-textarea') as HTMLTextAreaElement
    expect(area.value).toBe(REPORT_FILE)
    const edited = REPORT_FILE.replace('| 잠김 안내 | 오류 | **FAIL** | B-7 |', '| 잠김 안내 | 잠김 안내 없이 오류 화면 | **FAIL** | B-7 |').replace(
      '- C-2 (FAIL)\n  - 없음',
      '- C-2 (FAIL)\n  - [log] 재현: 3회 중 3회',
    )
    expect(edited).not.toBe(REPORT_FILE)
    await type(area, edited)
    await click(q(panel, 'document-window-save'))
    expect(store.saves()).toEqual([[REPORT, edited]])
    expect(store.files.get(REPORT)).toBe(edited)

    // The server answers its record as before (it does not read the file); the view shows the saved text.
    const check = (root: HTMLElement) => {
      const rows = qa(root, 'test-report-row')
      expect(rows.map((row) => row.getAttribute('data-case-id'))).toEqual(['C-1', 'C-2'])
      const cells = [...rows[1].querySelectorAll('td')].map(text)
      expect(cells.slice(1)).toEqual(['잠김 안내', '잠김 안내 없이 오류 화면', '재현: 3회 중 3회'])
      expect(text(rows[1])).toContain('⚑ B-7')
      // The verdict and the gate are the record's.
      expect(text(q(root, 'test-report-overall'))).toBe('✕실패')
      expect(q(root, 'test-report-gate')!.getAttribute('title')).toBe('관문 막힘')
      expect(q(root, 'test-report-source')).toBeNull()
    }
    await waitUntil(() => expect(q(panel, 'document-window-editor')).toBeNull())
    await waitUntil(() => check(panel))

    closeDocumentWindow(REPORT)
    await settle(3)
    expect(document.body.querySelector(`[data-test="document-window"][data-doc="${REPORT}"]`)).toBeNull()
    const again = await open(REPORT)
    await waitUntil(() => check(again))
    expect(reportRoute.requests).toHaveLength(3)
    expect(reportRoute.requests.every((request) => request.path.includes(REPORT))).toBe(true)
  })

  it("a verdict word changed in the report text is not taken: each row's verdict, the overall verdict, the gate and the counts stay the record's", async () => {
    const edited = REPORT_FILE.replace('| 오류 | **FAIL** | B-7 |', '| 오류 | **PASS** | B-7 |')
    expect(edited).not.toBe(REPORT_FILE)
    store.files.set(REPORT, edited)
    const panel = await open(REPORT)
    await waitUntil(() => expect(qa(panel, 'test-report-row-verdict').map((node) => node.getAttribute('title'))).toEqual(['통과', '실패']))
    // The required Case the record failed stays marked.
    expect(qa(panel, 'test-report-row').map((row) => row.classList.contains('tsr-row--bad'))).toEqual([false, true])
    expect(text(q(panel, 'test-report-overall'))).toBe('✕실패')
    expect(q(panel, 'test-report-gate')!.getAttribute('title')).toBe('관문 막힘')
    expect(text(q(panel, 'test-report-tile-fail'))).toBe('1✕')
  })

  it("a stale report: each row's verdict is its own run's record, the summary the valid result on the live source", async () => {
    answers.set(
      REPORT,
      () =>
        apiFake.ok(
          reportAnswer({
            basis_valid: false,
            effective_result: {
              summary: { overall: 'NOT_RUN', counts: { total: 2, pass: 0, fail: 0, blocked: 0, not_run: 2 } },
              cases: [
                { case_id: 'C-1', status: 'NOT_RUN', required: true },
                { case_id: 'C-2', status: 'NOT_RUN', required: true },
              ],
            },
          }),
        ),
    )
    const panel = await open(REPORT)
    await waitUntil(() => expect(qa(panel, 'test-report-row-verdict').map((node) => node.getAttribute('title'))).toEqual(['통과', '실패']))
    expect(text(q(panel, 'test-report-tile-not_run'))).toBe('2–')
  })

  it("a live run: a Case it reported shows the run's verdict, a pending Case waits, whatever the text says", async () => {
    store.files.set(REPORT, REPORT_PENDING_FILE.replace('| 대시보드 | 대기 (PENDING) |', '| 대시보드 | PASS (이번 run 결과) |'))
    answers.set(
      REPORT,
      () =>
        apiFake.ok(
          reportAnswer({
            report: { run_id: 'run-2', status: 'running', overall: null, cases: [{ case_no: 'C-1', case_status: 'FAIL', required: true }] },
            active_run: { run_id: 'run-2', status: 'running', phase: 'executing', case_total: 2, selected_case_ids: ['C-1', 'C-2'] },
            pending_case_ids: ['C-2'],
            effective_result: {
              summary: { overall: 'PASS', counts: passReport.summary.counts },
              cases: passReport.cases.map((item) => ({ case_id: item.case_no, status: 'PASS', required: true })),
            },
            gate: { applies: true, passed: false, overall: 'NOT_RUN', execution_active: true },
          }),
        ),
    )
    const panel = await open(REPORT)
    await waitUntil(() => expect(qa(panel, 'test-report-row-verdict')).toHaveLength(1))
    expect(q(panel, 'test-report-overall')).toBeNull()
    expect(qa(panel, 'test-report-row-verdict').map((node) => [node.closest('tr')!.getAttribute('data-case-id'), node.getAttribute('title')])).toEqual([
      ['C-1', '실패'],
    ])
    expect(qa(panel, 'test-report-row-pending').map((node) => node.closest('tr')!.getAttribute('data-case-id'))).toEqual(['C-2'])
  })

  it("a report text out of the report's shape is shown as written, under the record's verdict and gate", async () => {
    const panel = await open(REPORT)
    await click(q(panel, 'document-window-edit'))
    const edited = `${REPORT_FILE}\n검수 메모: 잠긴 계정은 수동으로 다시 확인했다.\n`
    await type(q(panel, 'document-window-textarea'), edited)
    await click(q(panel, 'document-window-save'))
    expect(store.saves()).toEqual([[REPORT, edited]])

    await waitUntil(() => expect(text(q(panel, 'test-report-overall'))).toBe('✕실패'))
    expect(q(panel, 'test-report-panel')).not.toBeNull()
    expect(q(panel, 'test-report-gate')!.getAttribute('title')).toBe('관문 막힘')
    expect(q(panel, 'test-report-table')).toBeNull()
    expect(text(q(q(panel, 'test-report-source')!, 'md-viewer-content'))).toContain('검수 메모: 잠긴 계정은 수동으로 다시 확인했다.')
  })

  it('a rerun of a passed report: progress leads while it is live, the verdict comes back when it is done', async () => {
    clock = fakeClock()
    const period = async () => {
      await clock!.advance(DOCUMENT_WINDOW_POLL_MS + DOCUMENT_WINDOW_REFRESH_COALESCE_MS + 200)
      await settle(3)
    }
    const passed = { summary: { overall: 'PASS', counts: passReport.summary.counts, required_counts: passReport.summary.required_counts }, cases: [] }
    store.files.set(REPORT, REPORT_PASS_FILE)
    answers.set(
      REPORT,
      () => apiFake.ok(reportAnswer({ report: passReport, effective_result: passed, gate: { applies: true, passed: true, overall: 'PASS' } })),
    )
    const panel = await open(REPORT)
    await waitUntil(() => expect(text(q(panel, 'test-report-overall'))).toBe('✓통과'))
    expect(q(panel, 'test-report-gate')!.getAttribute('title')).toBe('관문 통과')
    expect(qa(panel, 'test-report-row-verdict').map((node) => node.getAttribute('title'))).toEqual(['통과', '통과'])

    // The rerun is admitted: the server opens the pending report and links the run; the previous valid result stays.
    store.files.set(REPORT, REPORT_PENDING_FILE)
    answers.set(
      REPORT,
      () =>
        apiFake.ok(
          reportAnswer({
            report: { run_id: 'run-2', status: 'running', overall: null, cases: [] },
            active_run: { run_id: 'run-2', status: 'running', phase: 'executing', case_total: 2, selected_case_ids: ['C-1', 'C-2'] },
            pending_case_ids: ['C-1', 'C-2'],
            progress: { automated_total: 2, automated_completed: 0 },
            effective_result: passed,
            gate: { applies: true, passed: false, overall: 'NOT_RUN', execution_active: true },
          }),
        ),
    )
    await period()
    await waitUntil(() => expect(q(panel, 'test-report-overall')).toBeNull())
    expect(q(panel, 'test-report-gate')).toBeNull()
    const summary = qa(q(panel, 'test-report-summary')!, 'test-mark')
    expect(summary[0].getAttribute('data-key')).toBe('test.running')
    expect(summary[0].textContent).toBe('⋯0/2')
    expect(shown(q(panel, 'test-report-summary')!)).not.toContain('통과')
    expect(qa(panel, 'test-report-row-pending')).toHaveLength(2)
    expect(qa(panel, 'test-report-row-verdict')).toHaveLength(0)

    // Done: the new record, its report and its gate.
    store.files.set(REPORT, REPORT_FILE)
    answers.set(REPORT, () => apiFake.ok(reportAnswer()))
    await period()
    await waitUntil(() => expect(text(q(panel, 'test-report-overall'))).toBe('✕실패'))
    expect(q(panel, 'test-report-gate')!.getAttribute('title')).toBe('관문 막힘')
    expect(panel.querySelector('[data-key="test.running"]')).toBeNull()
    expect(qa(panel, 'test-report-row-pending')).toHaveLength(0)
    expect(qa(panel, 'test-report-row-verdict').map((node) => node.getAttribute('title'))).toEqual(['통과', '실패'])
  })
})
