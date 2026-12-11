// A test report's text in the document window: notes in the server's own markup and cells the view cannot say as written
// are saved with ✎ and shown as written when the view comes back and after the window is opened again, with the verdict and
// the gate still the record's; a url evidence the view cannot tell an address in is its text, never a link; a report holding
// escaped cells and checkers with spaces keeps its case table as the server wrote it; a note in a checker line is shown as
// written.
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
  escapedRecord,
  reportAnswer,
} from '@testkit/seed/features/documentWindow/specialDocumentWindowFixtures'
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
  answers.set(REPORT, () => apiFake.ok(reportAnswer()))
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

// Notes in the server's own markup, and cells the view could not say as written: each is saved with ✎, shown as written
// when the view comes back and after the window is opened again; no Case row stands for it.
const NOTE = 'Review note: reproduce on staging before release'
describe('a report text the view shows as written', () => {
  it.each([
    ['a quote line before the summary', REPORT_FILE.replace('\n\n## 요약', `\n> ${NOTE}\n\n## 요약`), NOTE],
    ['a heading before the summary', REPORT_FILE.replace('\n\n## 요약', `\n\n# ${NOTE}\n\n## 요약`), NOTE],
    ['an italic line by the footer', REPORT_FILE.replace(/\n$/, `\n*${NOTE}*\n`), NOTE],
    ['a verdict of its own', REPORT_FILE.replace('| 오류 | **FAIL** |', '| 오류 | **REVIEW_REQUIRED** |'), 'REVIEW_REQUIRED'],
    ['a required word of its own', REPORT_FILE.replace('| 잠긴 계정 | 필수 |', '| 잠긴 계정 | required after review |'), 'required after review'],
    ['a mode of its own', REPORT_FILE.replace('| 필수 | manual |', '| 필수 | manual (review) |'), 'manual (review)'],
  ])('a report text with %s: ✎ Save → the view and the window opened again show it as written', async (_case, edited, written) => {
    expect(edited).not.toBe(REPORT_FILE)
    const panel = await open(REPORT)
    await click(q(panel, 'document-window-edit'))
    await type(q(panel, 'document-window-textarea'), edited)
    await click(q(panel, 'document-window-save'))
    expect(store.saves()).toEqual([[REPORT, edited]])
    expect(store.files.get(REPORT)).toBe(edited)

    const check = (root: HTMLElement) => {
      expect(q(root, 'document-window-editor')).toBeNull()
      expect(text(q(root, 'test-report-overall'))).toBe('✕실패')
      expect(q(root, 'test-report-gate')!.getAttribute('title')).toBe('관문 막힘')
      // No row reads the text into another meaning (e.g. "not run" or "optional").
      expect(q(root, 'test-report-table')).toBeNull()
      expect(qa(root, 'test-report-row')).toHaveLength(0)
      const source = text(q(q(root, 'test-report-source')!, 'md-viewer-content'))
      expect(source).toContain(written)
      expect(source).toContain('잠김 안내')
    }
    await waitUntil(() => check(panel))
    closeDocumentWindow(REPORT)
    await settle(3)
    const again = await open(REPORT)
    await waitUntil(() => check(again))
  })
})

describe('a report text’s evidence and escaped cells', () => {
  it('a url evidence the view cannot tell an address in is its text as written, never a link', async () => {
    const panel = await open(REPORT)
    await click(q(panel, 'document-window-edit'))
    const edited = REPORT_FILE.replace('  - [url] 로그: https://ci.example/1', '  - [url] 로그: 빌드 화면 참고')
    await type(q(panel, 'document-window-textarea'), edited)
    await click(q(panel, 'document-window-save'))
    await waitUntil(() => expect([...qa(panel, 'test-report-row')[0].querySelectorAll('a')].map((link) => link.getAttribute('href'))).toEqual(['https://ci.example/jobs/17']))
    const row = qa(panel, 'test-report-row')[0]
    expect(text(row)).toContain('로그: 빌드 화면 참고')
  })

  it('a report holding `\\|` and checkers with spaces: its Case table as the server wrote it; ✎ Save → the view and the window opened again keep it', async () => {
    store.files.set(REPORT, ESCAPED_FILE)
    answers.set(REPORT, () => apiFake.ok(reportAnswer({ report: escapedRecord })))
    const check = (root: HTMLElement, otherActual: string) => {
      // The server's own report is its Case table (not the text as written), checker and time lines included.
      expect(q(root, 'test-report-source')).toBeNull()
      const rows = qa(root, 'test-report-row')
      expect(rows.map((row) => row.getAttribute('data-case-id'))).toEqual(['C-1', 'C-2'])
      // Each `\|` the values hold stays: the cell's escapes are undone once.
      expect(text(rows[0].querySelector('.tsr-case-title'))).toBe('Pattern \\|')
      const cells = [...rows[0].querySelectorAll('td')].map(text)
      expect(cells.slice(1, 3)).toEqual(['match \\|', 'actual \\| and a|b'])
      expect(text(rows[0])).toContain('⚑ ref \\|')
      const links = [...rows[0].querySelectorAll('a')]
      expect(links.map((link) => [link.textContent, link.getAttribute('href')])).toEqual([['CI \\| job: 17', 'https://ci.example/a|b']])
      expect(cells[3]).toContain('grep a\\|b: x \\| y')
      expect(text(rows[1].querySelectorAll('td')[2])).toBe(otherActual)
      // No checker, time or run id on screen; the verdict and the gate are the record's.
      expect(root.textContent).not.toContain('Test Engineer')
      expect(root.textContent).not.toContain('night shift')
      expect(text(q(root, 'test-report-overall'))).toBe('✕실패')
      expect(q(root, 'test-report-gate')!.getAttribute('title')).toBe('관문 막힘')
      expect(shown(root)).not.toMatch(TYPE_CODE)
    }
    const panel = await open(REPORT)
    await waitUntil(() => check(panel, '오류'))

    await click(q(panel, 'document-window-edit'))
    const area = q(panel, 'document-window-textarea') as HTMLTextAreaElement
    expect(area.value).toBe(ESCAPED_FILE)
    // An edit written in the server's escapes: `\\|` is `\|`.
    const edited = ESCAPED_FILE.replace('| 잠김 안내 | 오류 |', '| 잠김 안내 | 오류 \\\\| 재현 |')
    expect(edited).not.toBe(ESCAPED_FILE)
    await type(area, edited)
    await click(q(panel, 'document-window-save'))
    expect(store.saves()).toEqual([[REPORT, edited]])
    expect(store.files.get(REPORT)).toBe(edited)
    expect(q(panel, 'document-window-editor')).toBeNull()
    await waitUntil(() => check(panel, '오류 \\| 재현'))

    closeDocumentWindow(REPORT)
    await settle(3)
    const again = await open(REPORT)
    await waitUntil(() => check(again, '오류 \\| 재현'))
  })

  it('a note put in the line of who checked a Case is held to the record: ✎ Save → the text is shown as written, then and when opened again', async () => {
    store.files.set(REPORT, ESCAPED_FILE)
    answers.set(REPORT, () => apiFake.ok(reportAnswer({ report: escapedRecord })))
    const panel = await open(REPORT)
    await click(q(panel, 'document-window-edit'))
    const edited = ESCAPED_FILE.replace('· Test Engineer / 2026-10-11 10:05:00', '· Test Engineer / 2026-10-11 10:05:00 — 재확인 필요')
    expect(edited).not.toBe(ESCAPED_FILE)
    await type(q(panel, 'document-window-textarea'), edited)
    await click(q(panel, 'document-window-save'))
    expect(store.saves()).toEqual([[REPORT, edited]])

    const check = (root: HTMLElement) => {
      expect(text(q(root, 'test-report-overall'))).toBe('✕실패')
      expect(q(root, 'test-report-table')).toBeNull()
      expect(text(q(q(root, 'test-report-source')!, 'md-viewer-content'))).toContain('재확인 필요')
    }
    await waitUntil(() => check(panel))
    closeDocumentWindow(REPORT)
    await settle(3)
    const again = await open(REPORT)
    await waitUntil(() => check(again))
  })
})
