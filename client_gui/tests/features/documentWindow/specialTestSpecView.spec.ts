// A test scenario in the document window, as the App Shell mounts it (DocumentWindows): the shared scenario list's Cases and results; a live run marks its Cases pending and shows its progress; ✎ edits the stored
// text and Save writes it with its frontmatter and the view reads it again; a legacy, failed or not-yet-written scenario keeps
// the Markdown body, and turns into its scenario view once the server answers it as one; other types stay on the MD Viewer.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { DocumentWindows, closeAllDocumentWindows, openDocumentWindow } from '@/features/documentWindow'
import { DOCUMENT_WINDOW_POLL_MS, DOCUMENT_WINDOW_REFRESH_COALESCE_MS } from '@/features/documentWindow/useDocumentWindowEvents'
import { setCurrentUser } from '@/core/auth/currentUser'
import { apiFake, type Reply, type RouteHandle } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { cardContext } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { documentWindowStore, type DocumentWindowStore } from '@testkit/seed/features/documentWindow/documentWindowStore'
import {
  EMPTY_SPEC,
  FRONT,
  LEGACY,
  ORDER,
  RECORDS,
  SPEC,
  specAnswer,
} from '@testkit/seed/features/documentWindow/specialDocumentWindowFixtures'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const TEST_READ = 'GET /api/v1/documents/:doc/test-document'
const PLAN_READ = 'GET /api/v1/documents/:doc/work-plan'
const REVIEW_READ = 'GET /api/v1/documents/:doc/test-spec/case-reviews'
/** The case reviews (실시 · 결과) per document. */
const reviews = new Map<string, Record<string, unknown>[]>()

/** The test-document answer per document: a function, so a test can change what the server says next. */
const answers = new Map<string, () => Reply>()
let store: DocumentWindowStore
let specRoute: RouteHandle
let planRoute: RouteHandle
let clock: FakeClock | null = null

beforeEach(async () => {
  closeAllDocumentWindows()
  setCurrentUser({ username: 'worker', email: null, isAdmin: false })
  store = documentWindowStore()
  for (const [id, fields] of Object.entries(RECORDS)) store.record(id, fields)
  store.files.set(SPEC, `${FRONT}\n# 로그인 시나리오\n`)
  store.files.set(LEGACY, `${FRONT}\n# 옛 형식\n\n실행 명령 목록\n`)
  store.files.set(ORDER, '# 지시\n')
  answers.clear()
  answers.set(SPEC, () => apiFake.ok(specAnswer()))
  answers.set(LEGACY, () => apiFake.ok({ ok: true, kind: 'TS', doc_id: LEGACY, contract_version: 1 }))
  answers.set(EMPTY_SPEC, () => apiFake.ok({ ok: true, kind: 'TS', doc_id: EMPTY_SPEC, contract_version: null, can_start_spec: true }))
  specRoute = apiFake.on(TEST_READ, (request) => {
    const reply = answers.get(request.path.split('/')[4] ?? '')
    return reply ? reply() : httpError(404)
  })
  planRoute = apiFake.on(PLAN_READ, () => httpError(404))
  reviews.clear()
  apiFake.on(REVIEW_READ, (request) => apiFake.ok({ doc_id: request.path.split('/')[4], cases: reviews.get(request.path.split('/')[4] ?? '') ?? [] }))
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
/** Document type codes the operator never sees (TS, TSR, TR, T, D, … next to text or alone). */
const TYPE_CODE = /(^|[^A-Za-z0-9])(WP|TSC|TSR|TS|TR2|TR|NR|DS|DB|T2|D|L|P|N|T|R)(?=$|[^A-Za-z0-9])/
/** What the panel shows as text plus every tooltip and label in it. */
function shown(panel: HTMLElement): string {
  const titles = [...panel.querySelectorAll<HTMLElement>('[title]')].map((node) => node.getAttribute('title'))
  const labels = [...panel.querySelectorAll<HTMLElement>('[aria-label]')].map((node) => node.getAttribute('aria-label'))
  return [panel.textContent ?? '', ...titles, ...labels].join('\n')
}

describe('test scenario in the document window', () => {
  it('a specification scenario shows the read-only case list: execution from the recorded results, review result not judged yet', async () => {
    const panel = await open(SPEC)
    expect(q(panel, 'document-window-body')!.getAttribute('data-view')).toBe('test')
    expect(q(panel, 'test-spec-panel')).not.toBeNull()
    expect(q(panel, 'md-viewer')).toBeNull()
    expect(text(q(panel, 'test-scenario-tally'))).toContain('2 케이스')
    expect(text(q(panel, 'test-scenario-tally-pass'))).toBe('합격 0')
    expect(text(q(panel, 'test-scenario-tally-fail'))).toBe('불합격 0')
    expect(text(q(panel, 'test-scenario-tally-not_run'))).toBe('미실시 2')
    const stale = [...panel.querySelectorAll('[data-key="test.stale"]')]
    expect(stale).toHaveLength(1)
    expect(stale[0].getAttribute('title')).toBe('지금 소스와 다른 결과입니다')
    expect(stale[0].textContent).toBe('!')
    const cases = qa(panel, 'test-scenario-row')
    expect(cases.map(row => [row.getAttribute('data-case'), row.getAttribute('data-result'), text(row.querySelector('.tsl-title'))])).toEqual([
      ['C-1', 'pass', '올바른 비밀번호'], ['C-2', 'fail', '잠긴 계정'],
    ])
    expect(qa(panel, 'test-scenario-execution').map(text)).toEqual(['실시', '실시'])
    expect(qa(panel, 'test-scenario-result').map(text)).toEqual(['미실시', '미실시'])
    expect(q(panel, 'test-scenario-list')!.querySelectorAll('button')).toHaveLength(0)
    expect(shown(panel)).not.toMatch(TYPE_CODE)
  })

  it('reads the review result from the case reviews: the summary counts them and a fail shows its note on hover', async () => {
    reviews.set(SPEC, [
      { case_id: 'C-1', execution: 'done', review_result: 'pass', review_note: '', reviewed_by: 'reviewer', reviewed_at: '2026-12-01T10:00:00Z' },
      { case_id: 'C-2', execution: 'done', review_result: 'fail', review_note: '잠금 안내가 없음', reviewed_by: 'reviewer', reviewed_at: '2026-12-01T10:00:00Z' },
    ])
    const panel = await open(SPEC)
    expect(qa(panel, 'test-scenario-result').map(text)).toEqual(['합격', '불합격'])
    expect(qa(panel, 'test-scenario-result')[1].getAttribute('title')).toBe('잠금 안내가 없음')
    expect(text(q(panel, 'test-scenario-tally-pass'))).toBe('합격 1')
    expect(text(q(panel, 'test-scenario-tally-fail'))).toBe('불합격 1')
    expect(text(q(panel, 'test-scenario-tally-not_run'))).toBe('미실시 0')
    expect(q(panel, 'test-scenario-tally-broken')).toBeNull()
    expect(q(panel, 'test-scenario-tally-skipped')).toBeNull()
  })

  it('a live run marks its Cases pending and shows its progress', async () => {
    answers.set(
      SPEC,
      () =>
        apiFake.ok(
          specAnswer({
            active_run: { run_id: 'run-2', status: 'running', case_total: 2 },
            pending_case_ids: ['C-2'],
            progress: { automated_total: 2, automated_completed: 1 },
          }),
        ),
    )
    const panel = await open(SPEC)
    await waitUntil(() => expect(qa(panel, 'test-scenario-execution').map(text)).toEqual(['실시', '실행 중']))
    const running = panel.querySelector('[data-key="test.running"]')!
    expect(running.textContent).toBe('⋯1/2')
    expect(running.getAttribute('title')).toBe('실행 중 1/2')
    // The previous verdict is not shown as this run's.
    expect(panel.querySelector('[data-key="test.stale"]')).toBeNull()
  })

  it('✎ edits the stored text of a test document; Save writes it with the frontmatter and the view reads it again', async () => {
    const panel = await open(SPEC)
    await click(q(panel, 'document-window-edit'))
    const area = q(panel, 'document-window-textarea') as HTMLTextAreaElement
    expect(area.value).toBe('# 로그인 시나리오\n')
    const updated = specAnswer({ intro: '바뀐 소개' })
    updated.cases = (updated.cases as Array<Record<string, unknown>>).map((item) => item.case_id === 'C-1' ? { ...item, title: '변경된 케이스' } : item)
    answers.set(SPEC, () => apiFake.ok(updated))
    await type(area, '# 로그인 시나리오\n\n바뀐 소개\n\n## 변경된 케이스\n')
    await click(q(panel, 'document-window-save'))
    expect(store.saves()).toEqual([[SPEC, `${FRONT}\n# 로그인 시나리오\n\n바뀐 소개\n\n## 변경된 케이스\n`]])
    await waitUntil(() => expect(text(qa(panel, 'test-scenario-row')[0].querySelector('.tsl-title'))).toBe('변경된 케이스'))
    expect(specRoute.requests).toHaveLength(2)
  })

  it('a legacy test document keeps the Markdown body', async () => {
    const panel = await open(LEGACY)
    await waitUntil(() => expect(q(panel, 'test-document-body')!.getAttribute('data-state')).toBe('fallback'))
    expect(q(panel, 'test-spec-panel')).toBeNull()
    expect(q(panel, 'md-viewer-content')!.querySelector('h1')!.textContent).toBe('옛 형식')
  })

  it('a failed read keeps the Markdown body too (fail open, as v0.1)', async () => {
    answers.set(SPEC, () => httpError(500))
    const panel = await open(SPEC)
    await waitUntil(() => expect(q(panel, 'test-document-body')!.getAttribute('data-state')).toBe('fallback'))
    expect(q(panel, 'md-viewer-content')!.querySelector('h1')!.textContent).toBe('로그인 시나리오')
  })

  it('a scenario before it is written opens empty, and becomes its scenario view once the server has one', async () => {
    clock = fakeClock()
    const panel = await open(EMPTY_SPEC)
    await waitUntil(() => expect(q(panel, 'test-document-body')!.getAttribute('data-state')).toBe('fallback'))
    expect(text(q(panel, 'md-viewer'))).toBe('')

    store.files.set(EMPTY_SPEC, `${FRONT}\n# 시나리오\n`)
    answers.set(EMPTY_SPEC, () => apiFake.ok({ ...specAnswer(), doc_id: EMPTY_SPEC }))
    await clock.advance(DOCUMENT_WINDOW_POLL_MS + DOCUMENT_WINDOW_REFRESH_COALESCE_MS + 200)
    await settle(3)

    await waitUntil(() => expect(q(panel, 'test-document-body')!.getAttribute('data-state')).toBe('structured'))
    expect(qa(panel, 'test-scenario-row')).toHaveLength(2)
  })

  it('a document of another type stays on the MD Viewer', async () => {
    const panel = await open(ORDER)
    expect(q(panel, 'document-window-body')!.getAttribute('data-view')).toBe('markdown')
    expect(planRoute.requests).toHaveLength(0)
    expect(specRoute.requests).toHaveLength(0)
  })
})
